import unittest

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.auth.dependencies.auth import get_current_user
from app.core.database import Base, get_db
from app.main import app
from app.users.models.role import Role
from app.users.models.user import User


class TestJobsRouter(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Create an in-memory SQLite database for testing
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        self.SessionLocal = async_sessionmaker(
            bind=self.engine, class_=AsyncSession, expire_on_commit=False
        )
        self.db = self.SessionLocal()

        # Seed initial roles
        self.admin_role = Role(id=1, name="Admin", permissions=["admin"])
        self.student_role = Role(id=2, name="Student", permissions=["apply_job"])
        self.recruiter_role = Role(id=3, name="Recruiter", permissions=["create_job"])
        self.db.add_all([self.admin_role, self.student_role, self.recruiter_role])
        await self.db.commit()

        # Create mock users
        self.test_user = User(
            id=1,
            email="test_user@sbjit.edu.in",
            hashed_password="hashed_password",
            role_id=1,  # Set as Admin for testing all admin/posting endpoints
            is_active=True,
            is_verified=True,
        )
        self.student_user = User(
            id=2,
            email="student@sbjit.edu.in",
            hashed_password="hashed_password",
            role_id=2,  # Set as Student for applying for jobs
            is_active=True,
            is_verified=True,
        )
        self.db.add_all([self.test_user, self.student_user])
        await self.db.commit()
        await self.db.refresh(self.test_user)
        await self.db.refresh(self.student_user)

        self.current_user_id = 1

        async def override_get_db():
            async with self.SessionLocal() as session:
                yield session
                await session.commit()

        async def override_get_current_user():
            async with self.SessionLocal() as session:
                stmt = (
                    select(User)
                    .where(User.id == self.current_user_id)
                    .options(selectinload(User.role))
                )
                res = await session.execute(stmt)
                return res.scalar()

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user] = override_get_current_user

    async def asyncTearDown(self):
        app.dependency_overrides.clear()
        await self.db.close()
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await self.engine.dispose()

    async def test_full_jobs_flow(self):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            # 1. Create company
            company_payload = {
                "name": "SuperTech",
                "industry": "Tech",
                "location": "Boston",
                "description": "Building cool things.",
            }
            res = await ac.post("/api/v1/jobs/companies", json=company_payload)
            self.assertEqual(res.status_code, 201)
            company_id = res.json()["data"]["id"]

            # 2. Get company
            res = await ac.get(f"/api/v1/jobs/companies/{company_id}")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["data"]["name"], "SuperTech")

            # 3. List companies
            res = await ac.get("/api/v1/jobs/companies")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.json()["data"]), 1)

            # 4. Create Job Posting
            job_payload = {
                "title": "FastAPI Developer",
                "description": "Build high-performance REST APIs",
                "company_id": company_id,
                "job_type": "full-time",
                "workplace_type": "remote",
                "location": "Remote",
                "salary_min": 100000,
                "salary_max": 130000,
                "salary_range": "$100k-$130k",
                "required_skills": ["Python", "FastAPI"],
            }
            res = await ac.post("/api/v1/jobs", json=job_payload)
            self.assertEqual(res.status_code, 201)
            job_id = res.json()["data"]["id"]

            # 5. List Jobs
            res = await ac.get("/api/v1/jobs")
            self.assertEqual(res.status_code, 200)
            self.assertGreaterEqual(len(res.json()["data"]), 1)

            # 6. Get Job details
            res = await ac.get(f"/api/v1/jobs/{job_id}")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["data"]["title"], "FastAPI Developer")

            # 7. Update Job
            update_payload = {"title": "Lead FastAPI Developer"}
            res = await ac.put(f"/api/v1/jobs/{job_id}", json=update_payload)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["data"]["title"], "Lead FastAPI Developer")

            # 8. Apply for job (as Student)
            self.current_user_id = 2
            app_payload = {
                "job_posting_id": job_id,
                "resume_url": "http://example.com/cv.pdf",
                "cover_letter": "Hire me please",
            }
            res = await ac.post(f"/api/v1/jobs/{job_id}/apply", json=app_payload)
            self.assertEqual(res.status_code, 201)
            app_id = res.json()["data"]["id"]

            # 9. Get my applications (as Student)
            res = await ac.get("/api/v1/jobs/applications/me")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.json()["data"]), 1)

            # 10. Get job applications (as Admin)
            self.current_user_id = 1
            res = await ac.get(f"/api/v1/jobs/{job_id}/applications")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.json()["data"]), 1)

            # 11. Update application status (as Admin)
            status_payload = {"status": "accepted"}
            res = await ac.patch(
                f"/api/v1/jobs/applications/{app_id}", json=status_payload
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["data"]["status"], "accepted")

            # 12. Create referral request (as Student)
            self.current_user_id = 2
            ref_payload = {
                "job_posting_id": job_id,
                "referred_user_id": 1,
                "message": "Refer me!",
            }
            res = await ac.post("/api/v1/jobs/referrals", json=ref_payload)
            self.assertEqual(res.status_code, 201)

            # 13. Get referrals (as Student)
            res = await ac.get("/api/v1/jobs/referrals")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.json()["data"]), 1)

            # 14. Delete Job (as Admin)
            self.current_user_id = 1
            res = await ac.delete(f"/api/v1/jobs/{job_id}")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["message"], "Job posting deleted successfully")

            # Verify deleted
            res = await ac.get(f"/api/v1/jobs/{job_id}")
            self.assertEqual(res.status_code, 404)

    async def test_job_posting_role_restrictions(self):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            # Ensure company exists (created as Admin)
            self.current_user_id = 1
            comp_res = await ac.post(
                "/api/v1/jobs/companies",
                json={"name": "RoleCheckCorp", "industry": "Tech"},
            )
            self.assertEqual(comp_res.status_code, 201)
            company_id = comp_res.json()["data"]["id"]

            # Replace seeded Student role (id=2) with id=4 (matching seed_db.py)
            await self.db.delete(self.student_user)
            await self.db.delete(self.student_role)
            await self.db.commit()

            student4_role = Role(id=4, name="Student", permissions=["apply_job"])
            alumni_role = Role(id=5, name="Alumni", permissions=["create_job"])
            faculty_role = Role(id=6, name="Faculty", permissions=["create_job"])
            hod_role = Role(id=7, name="HOD", permissions=["create_job"])
            tpo_role = Role(id=9, name="TPO", permissions=["create_job"])
            self.db.add_all(
                [student4_role, alumni_role, faculty_role, hod_role, tpo_role]
            )
            await self.db.commit()

            test_users = [
                User(
                    id=10,
                    email="stu4@sbjit.edu.in",
                    hashed_password="h",
                    role_id=4,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id=11,
                    email="alum@sbjit.edu.in",
                    hashed_password="h",
                    role_id=5,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id=12,
                    email="fac@sbjit.edu.in",
                    hashed_password="h",
                    role_id=6,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id=13,
                    email="hod@sbjit.edu.in",
                    hashed_password="h",
                    role_id=7,
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id=14,
                    email="tpo@sbjit.edu.in",
                    hashed_password="h",
                    role_id=9,
                    is_active=True,
                    is_verified=True,
                ),
            ]
            self.db.add_all(test_users)
            await self.db.commit()

            job_payload = {
                "title": "Software Engineer",
                "description": "Build scalable web apps",
                "company_id": company_id,
                "job_type": "full-time",
                "workplace_type": "remote",
            }

            # Student (role_id=4) must be rejected from jobs, companies & opps
            self.current_user_id = 10
            res = await ac.post("/api/v1/jobs", json=job_payload)
            self.assertEqual(res.status_code, 403)
            comp_deny = await ac.post(
                "/api/v1/jobs/companies",
                json={"name": "DeniedCorp", "industry": "Tech"},
            )
            self.assertEqual(comp_deny.status_code, 403)
            opp_deny = await ac.post(
                "/api/v1/opportunities",
                json={
                    "title": "Denied Opp",
                    "description": "Student should not post",
                    "opportunity_type": "INTERNSHIP",
                },
            )
            self.assertEqual(opp_deny.status_code, 403)

            # Alumni, Faculty, HOD, and TPO must be allowed to post job opportunities
            for poster_id in (11, 12, 13, 14):
                self.current_user_id = poster_id
                res = await ac.post("/api/v1/jobs", json=job_payload)
                self.assertEqual(res.status_code, 201)

            # Faculty, HOD, and TPO must be allowed to create academic opportunities
            for opp_poster_id in (12, 13, 14):
                self.current_user_id = opp_poster_id
                opp_res = await ac.post(
                    "/api/v1/opportunities",
                    json={
                        "title": f"Dept Opportunity {opp_poster_id}",
                        "description": "Open for students",
                        "opportunity_type": "INTERNSHIP",
                    },
                )
                self.assertEqual(opp_res.status_code, 201)
