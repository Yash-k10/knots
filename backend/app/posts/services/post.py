from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthorizationError, NotFoundError
from app.posts.models.comment import Comment
from app.posts.models.like import Like
from app.posts.models.post import Post
from app.posts.repository.comment import CommentRepository
from app.posts.repository.like import LikeRepository
from app.posts.repository.post import PostRepository
from app.posts.schemas.post import (
    CommentCreate,
    PostCreate,
    PostDetailResponse,
    PostResponse,
    PostUpdate,
)


class PostService:
    """Business-logic layer for Posts, Comments, and Likes."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.post_repo = PostRepository(db)
        self.comment_repo = CommentRepository(db)
        self.like_repo = LikeRepository(db)

    # ── Post CRUD ────────────────────────────────────────────────────────────

    async def create_post(self, author_id: int, payload: PostCreate) -> Post:
        """Create a new post."""
        from app.core.cache import feed_cache

        data = payload.model_dump()
        data["author_id"] = author_id
        post = await self.post_repo.create(data)
        await self.db.commit()
        feed_cache.clear()
        detailed_post = await self.post_repo.get_with_details(post.id)
        return detailed_post or post

    async def get_post(self, post_id: int) -> Post:
        """Fetch a single post or raise NotFoundError."""
        post = await self.post_repo.get(post_id)
        if not post:
            raise NotFoundError(message=f"Post with id {post_id} not found")
        return post

    async def get_post_detail(
        self,
        post_id: int,
        current_user_id: int | None = None,
        user_role: str | None = None,
    ) -> PostDetailResponse:
        """Fetch a post with full details (comments, likes, author) and verify visibility."""
        post = await self.post_repo.get_with_details(post_id)
        if not post:
            raise NotFoundError(message=f"Post with id {post_id} not found")

        # All posts are visible to everyone - no visibility check needed

        is_liked = False
        if current_user_id:
            existing = await self.like_repo.get_by_post_and_user(
                post_id, current_user_id
            )
            is_liked = existing is not None

        return PostDetailResponse(
            id=post.id,
            author_id=post.author_id,
            author=post.author,
            content=post.content,
            image_url=post.image_url,
            visibility=post.visibility,
            created_at=post.created_at,
            updated_at=post.updated_at,
            likes_count=len(post.likes),
            comments_count=len(post.comments),
            is_liked=is_liked,
            comments=post.comments,
        )

    async def get_feed(
        self,
        skip: int = 0,
        limit: int = 20,
        current_user_id: int | None = None,
        user_role: str | None = None,
    ) -> list[PostResponse]:
        """Fetch the post feed (newest first) matching role visibility permissions with in-memory caching."""
        from app.core.cache import feed_cache

        cache_key = f"feed_rows:{skip}:{limit}"
        feed_rows = feed_cache.get(cache_key)

        if feed_rows is None:
            feed_rows = await self.post_repo.get_feed(
                skip=skip,
                limit=limit,
                user_role=user_role,
                current_user_id=current_user_id,
            )
            feed_cache.set(cache_key, feed_rows, ttl_seconds=15.0)

        # Batch-load liked status in ONE query instead of N individual queries
        liked_post_ids: set[int] = set()
        if current_user_id and feed_rows:
            post_ids = [row["post"].id for row in feed_rows]
            liked_post_ids = await self.like_repo.get_liked_post_ids(
                post_ids, current_user_id
            )

        results: list[PostResponse] = []
        for row in feed_rows:
            post = row["post"]
            results.append(
                PostResponse(
                    id=post.id,
                    author_id=post.author_id,
                    author=post.author,
                    content=post.content,
                    image_url=post.image_url,
                    visibility=post.visibility,
                    created_at=post.created_at,
                    updated_at=post.updated_at,
                    likes_count=row["likes_count"],
                    comments_count=row["comments_count"],
                    is_liked=post.id in liked_post_ids,
                )
            )
        return results

    async def get_posts_by_author(
        self, author_id: int, skip: int = 0, limit: int = 20
    ) -> list[PostResponse]:
        """Fetch all posts by a specific author with in-memory TTL caching."""
        from app.core.cache import feed_cache

        cache_key = f"author_posts:{author_id}:{skip}:{limit}"
        cached = feed_cache.get(cache_key)
        if cached is not None:
            return cached

        rows = await self.post_repo.get_by_author_rows(
            author_id, skip=skip, limit=limit
        )
        results = [
            PostResponse(
                id=row["post"].id,
                author_id=row["post"].author_id,
                author=row["post"].author,
                content=row["post"].content,
                image_url=row["post"].image_url,
                visibility=row["post"].visibility,
                created_at=row["post"].created_at,
                updated_at=row["post"].updated_at,
                likes_count=row["likes_count"],
                comments_count=row["comments_count"],
            )
            for row in rows
        ]
        feed_cache.set(cache_key, results, ttl_seconds=15.0)
        return results

    async def update_post(
        self, post_id: int, author_id: int, payload: PostUpdate
    ) -> Post:
        """Update a post (only the author can update)."""
        post = await self.get_post(post_id)
        if post.author_id != author_id:
            raise AuthorizationError(message="You can only edit your own posts")

        update_data = payload.model_dump(exclude_unset=True)
        if not update_data:
            detailed = await self.post_repo.get_with_details(post.id)
            return detailed or post

        updated = await self.post_repo.update(post, update_data)
        await self.db.commit()
        from app.core.cache import feed_cache

        feed_cache.clear()
        detailed = await self.post_repo.get_with_details(updated.id)
        return detailed or updated

    async def delete_post(
        self, post_id: int, user_id: int, user_role: str | None = None
    ) -> Post:
        """Delete a post (author, Admin, or Super Admin can delete)."""
        post = await self.get_post(post_id)
        role_str = (user_role or "").lower().strip()
        is_admin_or_superadmin = role_str in (
            "admin",
            "super admin",
            "superadmin",
            "controller",
        )
        if post.author_id != user_id and not is_admin_or_superadmin:
            raise AuthorizationError(
                message="You do not have permission to delete this post"
            )

        from app.core.cache import feed_cache

        feed_cache.clear()
        removed = await self.post_repo.remove(post_id)
        await self.db.commit()
        return removed

    # ── Likes ────────────────────────────────────────────────────────────────

    async def like_post(self, post_id: int, user_id: int) -> Like:
        """Like a post idempotently. If already liked, returns existing like."""
        post = await self.get_post(post_id)  # ensure post exists

        existing = await self.like_repo.get_by_post_and_user(post_id, user_id)
        if existing:
            return existing

        like = await self.like_repo.create({"post_id": post_id, "user_id": user_id})
        from app.core.cache import feed_cache

        feed_cache.clear()

        if post.author_id != user_id:
            try:
                from app.notifications.services.notification import (
                    NotificationService,
                )
                from app.profiles.repository.profile import ProfileRepository

                prof_repo = ProfileRepository(self.db)
                liker_prof = await prof_repo.get_by_user_id(user_id)
                liker_name = (
                    f"{liker_prof.first_name} {liker_prof.last_name}".strip()
                    if (
                        liker_prof
                        and hasattr(liker_prof, "first_name")
                        and liker_prof.first_name
                    )
                    else "A member"
                )
                notif_service = NotificationService(self.db)
                await notif_service.create_notification(
                    user_id=post.author_id,
                    title="New Like",
                    content=f"{liker_name} liked your post.",
                    type="like",
                )
            except Exception:
                pass

        await self.db.commit()
        return like

    async def unlike_post(self, post_id: int, user_id: int) -> None:
        """Remove a like from a post idempotently."""
        existing = await self.like_repo.get_by_post_and_user(post_id, user_id)
        if existing:
            await self.like_repo.remove(existing.id)
            from app.core.cache import feed_cache

            feed_cache.clear()
            await self.db.commit()

    # ── Comments ─────────────────────────────────────────────────────────────

    async def add_comment(
        self, post_id: int, author_id: int, payload: CommentCreate
    ) -> Comment:
        """Add a comment to a post."""
        post = await self.get_post(post_id)  # ensure post exists

        comment = await self.comment_repo.create(
            {
                "post_id": post_id,
                "author_id": author_id,
                "content": payload.content,
            }
        )
        from app.core.cache import feed_cache

        feed_cache.clear()

        if post.author_id != author_id:
            from app.notifications.services.notification import NotificationService
            from app.profiles.repository.profile import ProfileRepository

            prof_repo = ProfileRepository(self.db)
            commenter_prof = await prof_repo.get_by_user_id(author_id)
            commenter_name = (
                f"{commenter_prof.first_name} {commenter_prof.last_name}"
                if (commenter_prof and commenter_prof.first_name)
                else "A user"
            )
            notif_service = NotificationService(self.db)
            await notif_service.create_notification(
                user_id=post.author_id,
                title="New Comment",
                content=f'{commenter_name} commented on your post: "{payload.content}"',
                type="comment",
            )

        loaded_comment = await self.comment_repo.get_by_id_with_author(comment.id)
        await self.db.commit()
        return loaded_comment or comment

    async def get_comments(
        self, post_id: int, skip: int = 0, limit: int = 50
    ) -> list[Comment]:
        """Fetch comments for a post, oldest first."""
        await self.get_post(post_id)  # ensure post exists
        return await self.comment_repo.get_by_post(post_id, skip=skip, limit=limit)

    async def delete_comment(
        self, post_id: int, comment_id: int, user_id: int, user_role: str | None = None
    ) -> None:
        """Delete a comment (comment author, post author, Admin, or Super Admin)."""
        comment = await self.comment_repo.get(comment_id)
        if not comment:
            raise NotFoundError(message=f"Comment with id {comment_id} not found")
        if comment.post_id != post_id:
            raise NotFoundError(message="Comment does not belong to this post")

        post = await self.get_post(post_id)
        role_str = (user_role or "").lower().strip()
        is_admin_or_superadmin = role_str in ("admin", "super admin", "superadmin")
        is_post_owner = post.author_id == user_id
        is_comment_author = comment.author_id == user_id

        if not (is_comment_author or is_post_owner or is_admin_or_superadmin):
            raise AuthorizationError(
                message="You do not have permission to delete this comment"
            )

        await self.comment_repo.remove(comment_id)
        from app.core.cache import feed_cache

        feed_cache.clear()
        await self.db.commit()
