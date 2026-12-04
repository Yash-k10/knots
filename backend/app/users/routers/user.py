from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies.auth import RoleRequired, get_current_user
from app.core.database import get_db
from app.core.exceptions import AuthorizationError
from app.core.response_models import APIResponse
from app.users.models.user import User
from app.users.schemas.role import RoleResponse, UserRoleUpdate
from app.users.schemas.user import ChangePassword, UserCreate, UserResponse, UserUpdate
from app.users.services.user import UserService

router = APIRouter(prefix="/users", tags=["Users"])


@router.post("", response_model=APIResponse[UserResponse])
async def create_user(payload: UserCreate, db: AsyncSession = Depends(get_db)):
    """Register a new user in the platform."""
    from app.core.cache import dept_cache

    service = UserService(db)
    user = await service.create_user(payload)
    dept_cache.clear()
    return APIResponse(message="User registered successfully", data=user)


@router.get("/me", response_model=APIResponse[UserResponse])
async def read_user_me(current_user: User = Depends(get_current_user)):
    """Retrieve details of the currently authenticated user."""
    return APIResponse(data=current_user)


@router.delete("/me", response_model=APIResponse[UserResponse])
async def delete_user_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Permanently delete the currently authenticated user's account and profile data."""
    service = UserService(db)
    user = await service.delete_user(current_user.id)
    return APIResponse(message="Account deleted successfully", data=user)


@router.post("/me/change-password", response_model=APIResponse[UserResponse])
async def change_password(
    payload: ChangePassword,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Change the current user's password after verifying the current one."""
    service = UserService(db)
    user = await service.change_password(current_user.id, payload)
    return APIResponse(message="Password changed successfully", data=user)


@router.get("/roles", response_model=APIResponse[list[RoleResponse]])
async def list_roles(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve all available database roles (authenticated users only)."""
    service = UserService(db)
    roles = await service.get_all_roles()
    return APIResponse(data=roles)


@router.get("", response_model=APIResponse[list[UserResponse]])
async def list_users(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    department: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve a paginated list of users with departmental isolation for Controllers."""
    from app.core.cache import dept_cache

    is_viewer_superadmin = bool(
        current_user.role and current_user.role.name == "Super Admin"
    )
    role_name = current_user.role.name.lower().strip() if current_user.role else ""
    dept_target = (
        (current_user.profile.department or "").strip().lower()
        if role_name == "controller" and current_user.profile
        else (department.strip().lower() if department else "")
    )
    cache_key = (
        f"users_list:{skip}:{limit}:{is_viewer_superadmin}:{role_name}:{dept_target}"
    )
    cached = dept_cache.get(cache_key)
    if cached is not None:
        return APIResponse(data=cached)

    service = UserService(db)
    users = await service.list_users(skip=skip, limit=limit)
    if not is_viewer_superadmin:
        users = [u for u in users if not (u.role and u.role.name == "Super Admin")]

    if role_name == "controller":
        if dept_target:
            users = [
                u
                for u in users
                if u.profile
                and u.profile.department
                and dept_target in u.profile.department.lower()
            ]
    elif department and department.strip() and department.upper() != "ALL":
        filter_dept = department.strip().lower()
        users = [
            u
            for u in users
            if u.profile
            and u.profile.department
            and filter_dept in u.profile.department.lower()
        ]

    serialized = [UserResponse.model_validate(u) for u in users]
    dept_cache.set(cache_key, serialized, ttl_seconds=30.0)
    return APIResponse(data=serialized)


@router.get("/{user_id}", response_model=APIResponse[UserResponse])
async def read_user(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve details of a specific user by ID."""
    from app.core.exceptions import NotFoundError

    service = UserService(db)
    user = await service.get_user(user_id)
    is_viewer_superadmin = current_user.role and current_user.role.name == "Super Admin"
    if (
        user.role
        and user.role.name == "Super Admin"
        and current_user.id != user_id
        and not is_viewer_superadmin
    ):
        raise NotFoundError(message="User not found")
    return APIResponse(data=user)


@router.patch("/{user_id}", response_model=APIResponse[UserResponse])
async def update_user(
    user_id: int,
    payload: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update a user's details. Users can only update their own account unless they are Admin or Super Admin."""
    role_name = current_user.role.name.lower().strip() if current_user.role else ""
    is_admin = current_user.role_id == 1 or role_name in (
        "admin",
        "super admin",
        "superadmin",
        "central admin",
        "central_admin",
    )
    if current_user.id != user_id and not is_admin:
        raise AuthorizationError("You are not authorized to update this user")

    if payload.is_active is not None and not is_admin:
        raise AuthorizationError("Only administrators can activate/deactivate accounts")

    from app.core.cache import dept_cache

    service = UserService(db)
    user = await service.update_user(user_id, payload)
    dept_cache.clear()
    return APIResponse(message="User updated successfully", data=user)


@router.delete("/{user_id}", response_model=APIResponse[UserResponse])
async def delete_user(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a user account. Users can delete their own account; Admins can delete any account; Controllers can delete student accounts of their department."""
    role_name = current_user.role.name.lower().strip() if current_user.role else ""
    is_admin = current_user.role_id == 1 or role_name in (
        "admin",
        "super admin",
        "superadmin",
        "central admin",
        "central_admin",
    )
    service = UserService(db)

    if current_user.id != user_id and not is_admin:
        if role_name == "controller":
            target_user = await service.get_user(user_id)
            target_role = (
                target_user.role.name.lower().strip() if target_user.role else ""
            )
            curr_dept = (
                (current_user.profile.department or "").strip().lower()
                if current_user.profile
                else ""
            )
            target_dept = (
                (target_user.profile.department or "").strip().lower()
                if target_user.profile
                else ""
            )
            is_same_dept = bool(
                curr_dept
                and target_dept
                and (curr_dept in target_dept or target_dept in curr_dept)
            )
            if target_role != "student" or not is_same_dept:
                raise AuthorizationError(
                    "Controllers can only delete student accounts belonging to their specific department"
                )
        else:
            raise AuthorizationError("You are not authorized to delete this user")

    from app.core.cache import dept_cache

    user = await service.delete_user(user_id)
    dept_cache.clear()
    return APIResponse(message="User deleted successfully", data=user)


@router.put("/{user_id}/role", response_model=APIResponse[UserResponse])
async def update_user_role(
    user_id: int,
    payload: UserRoleUpdate,
    current_user: User = Depends(RoleRequired(["Admin"])),
    db: AsyncSession = Depends(get_db),
):
    """Update a user's role (Admin only)."""
    from app.core.cache import dept_cache

    service = UserService(db)
    user = await service.update_user_role(user_id, payload.role_id)
    dept_cache.clear()
    return APIResponse(message="User role updated successfully", data=user)
