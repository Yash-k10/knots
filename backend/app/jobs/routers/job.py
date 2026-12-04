from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies.auth import RoleRequired, get_current_user
from app.core.database import get_db
from app.core.exceptions import AuthorizationError
from app.core.response_models import APIResponse
from app.jobs.models.enums import JobStatusEnum, JobTypeEnum, WorkplaceTypeEnum
from app.jobs.schemas.application import (
    ApplicationCreate,
    ApplicationResponse,
    ApplicationUpdate,
)
from app.jobs.schemas.company import (
    CompanyCreate,
    CompanyResponse,
)
from app.jobs.schemas.job_posting import (
    JobPostingCreate,
    JobPostingResponse,
    JobPostingUpdate,
)
from app.jobs.schemas.referral import (
    DirectReferralEmailRequest,
    ReferralCreate,
    ReferralResponse,
)
from app.jobs.services.application import ApplicationService
from app.jobs.services.company import CompanyService
from app.jobs.services.job import JobService
from app.jobs.services.referral import ReferralService
from app.users.models.user import User

router = APIRouter(prefix="/jobs", tags=["Jobs"])


def _is_user_admin(user: User) -> bool:
    if getattr(user, "role_id", None) in (1, 2, 9):
        return True
    if getattr(user, "role", None) is not None:
        r = user.role.name.lower().strip()
        return r in (
            "admin",
            "super admin",
            "superadmin",
            "central admin",
            "central_admin",
            "controller",
            "tpo",
            "management",
        )
    return False


# --- Companies Endpoints ---


@router.post(
    "/companies",
    response_model=APIResponse[CompanyResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_company(
    payload: CompanyCreate,
    current_user: User = Depends(
        RoleRequired(
            [
                "Alumni",
                "Faculty",
                "HOD",
                "TPO",
                "T&P",
                "Controller",
                "Coordinator",
                "Admin",
                "Super Admin",
                "Central Admin",
                "Management",
            ]
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    """Create a new company profile."""
    service = CompanyService(db)
    company = await service.create_company(payload)
    return APIResponse(message="Company created successfully", data=company)


@router.get("/companies", response_model=APIResponse[list[CompanyResponse]])
async def list_companies(
    search: str | None = Query(None, description="Search company by name"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve list of companies."""
    service = CompanyService(db)
    companies = await service.list_companies(search=search, skip=skip, limit=limit)
    return APIResponse(data=companies)


@router.get("/companies/{company_id}", response_model=APIResponse[CompanyResponse])
async def get_company(
    company_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Get details for a specific company."""
    service = CompanyService(db)
    company = await service.get_company(company_id)
    return APIResponse(data=company)


# --- Applications & Referrals Listing Endpoints ---


@router.get("/applications/me", response_model=APIResponse[list[ApplicationResponse]])
async def read_my_applications(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve all job applications submitted by current user."""
    service = ApplicationService(db)
    applications = await service.get_user_applications(
        applicant_id=current_user.id, skip=skip, limit=limit
    )
    return APIResponse(data=applications)


@router.get("/referrals", response_model=APIResponse[list[ReferralResponse]])
async def read_my_referrals(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve all referral requests submitted by current user."""
    service = ReferralService(db)
    referrals = await service.get_user_referrals(
        user_id=current_user.id, skip=skip, limit=limit
    )
    return APIResponse(data=referrals)


@router.post(
    "/referrals",
    response_model=APIResponse[ReferralResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_referral(
    payload: ReferralCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Submit a referral request for a job posting."""
    service = ReferralService(db)
    referral = await service.create_referral(
        referrer_id=current_user.id, referral_in=payload
    )
    return APIResponse(message="Referral submitted successfully", data=referral)


@router.post(
    "/referrals/direct-email",
    response_model=APIResponse[dict],
    status_code=status.HTTP_200_OK,
)
async def send_direct_alumni_referral_email(
    payload: DirectReferralEmailRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send a direct referral request email and in-app message to a specific alumni."""
    service = ReferralService(db)
    result = await service.send_direct_referral_email(
        current_user_id=current_user.id, payload=payload
    )
    return APIResponse(
        message=result.get("message", "Referral email delivered successfully"),
        data=result,
    )


# --- Job Postings Endpoints ---


@router.post(
    "",
    response_model=APIResponse[JobPostingResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_job(
    payload: JobPostingCreate,
    current_user: User = Depends(
        RoleRequired(
            [
                "Alumni",
                "Faculty",
                "HOD",
                "TPO",
                "T&P",
                "Controller",
                "Coordinator",
                "Admin",
                "Super Admin",
                "Central Admin",
                "Management",
            ]
        )
    ),
    db: AsyncSession = Depends(get_db),
):
    """Post a new job or referral opportunity (Alumni, Faculty, HOD, TPO)."""
    service = JobService(db)
    job = await service.create_job(current_user.id, payload)
    return APIResponse(message="Job posting created successfully", data=job)


@router.get("", response_model=APIResponse[list[JobPostingResponse]])
async def read_jobs(
    search: str | None = Query(
        None, description="Search keyword in title, description or location"
    ),
    job_type: str | None = Query(None, description="Filter by job type"),
    workplace_type: str | None = Query(None, description="Filter by workplace type"),
    company_id: int | None = Query(None, description="Filter by company ID"),
    status: str | None = Query(None, description="Filter by job status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve list of job opportunities with search and filtering."""
    parsed_job_type: JobTypeEnum | None = None
    if job_type and job_type.upper() != "ALL":
        jt_norm = job_type.strip().lower().replace("_", "-")
        for member in JobTypeEnum:
            if (
                member.value == jt_norm
                or member.name.lower().replace("_", "-") == jt_norm
            ):
                parsed_job_type = member
                break

    parsed_workplace: WorkplaceTypeEnum | None = None
    if workplace_type and workplace_type.upper() != "ALL":
        wp_norm = workplace_type.strip().lower().replace("_", "-")
        for member in WorkplaceTypeEnum:
            if (
                member.value == wp_norm
                or member.name.lower().replace("_", "-") == wp_norm
            ):
                parsed_workplace = member
                break

    parsed_status: JobStatusEnum | None = JobStatusEnum.OPEN
    if status and status.upper() != "ALL":
        st_norm = status.strip().lower()
        for member in JobStatusEnum:
            if member.value == st_norm or member.name.lower() == st_norm:
                parsed_status = member
                break

    service = JobService(db)
    jobs = await service.list_jobs(
        search=search,
        job_type=parsed_job_type,
        workplace_type=parsed_workplace,
        company_id=company_id,
        status=parsed_status,
        skip=skip,
        limit=limit,
    )

    # Role-Based Access Control for Opportunities section
    role_name = getattr(current_user, "role", None)
    role_str = (
        role_name.name.lower().strip()
        if (role_name and getattr(role_name, "name", None))
        else "student"
    )
    is_admin = current_user.role_id == 1 or role_str in (
        "admin",
        "super admin",
        "superadmin",
        "management",
        "central admin",
    )

    allowed_roles = [
        "controller",
        "tpo",
        "alumni",
        "student",
        "faculty",
        "hod",
        "recruiter",
        "dean",
        "principal",
        "ceo",
    ]
    if not is_admin and role_str not in allowed_roles:
        raise AuthorizationError(
            message="Your role is not authorized to access Opportunities."
        )

    # Departmental Opportunity Isolation:
    # If a job was posted by a Controller, it is specific to that Controller's department.
    # - If viewer is a Controller: they see their department's controller jobs + all campus-wide (TPO/Alumni/Admin) jobs.
    # - If viewer is a Student: they see their department's controller jobs + all campus-wide (TPO/Alumni/Admin) jobs.
    # - If viewer is TPO / Alumni / Admin: they see all opportunities.
    if role_str in ("controller", "student"):
        user_dept = (
            current_user.profile.department.strip().lower()
            if getattr(current_user, "profile", None)
            and current_user.profile.department
            else None
        )
        filtered_jobs = []
        for j in jobs:
            poster = getattr(j, "posted_by", None)
            poster_role = (
                poster.role.name.lower().strip()
                if (poster and getattr(poster, "role", None) and poster.role.name)
                else ""
            )
            # If posted by a controller, it's specific to that controller's department
            if poster_role == "controller" or (
                poster and getattr(poster, "role_id", None) == 8
            ):
                poster_dept = (
                    poster.profile.department.strip().lower()
                    if poster
                    and getattr(poster, "profile", None)
                    and poster.profile.department
                    else ""
                )
                if user_dept:
                    if (
                        poster_dept == user_dept
                        or user_dept in poster_dept
                        or poster_dept in user_dept
                    ):
                        filtered_jobs.append(j)
                else:
                    filtered_jobs.append(j)
            else:
                # Posted by TPO, Alumni, Admin, etc. -> campus-wide, available to all
                filtered_jobs.append(j)
        jobs = filtered_jobs

    return APIResponse(data=jobs)


@router.get("/{job_id}", response_model=APIResponse[JobPostingResponse])
async def get_job_details(
    job_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Retrieve detailed information about a single job posting."""
    service = JobService(db)
    job = await service.get_job(job_id)
    return APIResponse(data=job)


@router.put("/{job_id}", response_model=APIResponse[JobPostingResponse])
async def update_job(
    job_id: int,
    payload: JobPostingUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update an existing job posting."""
    service = JobService(db)
    is_admin = _is_user_admin(current_user)
    job = await service.update_job(
        job_id=job_id, user_id=current_user.id, job_in=payload, is_admin=is_admin
    )
    return APIResponse(message="Job posting updated successfully", data=job)


@router.delete("/{job_id}", response_model=APIResponse[dict])
async def delete_job(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a job posting."""
    service = JobService(db)
    is_admin = _is_user_admin(current_user)
    await service.delete_job(job_id=job_id, user_id=current_user.id, is_admin=is_admin)
    return APIResponse(message="Job posting deleted successfully", data={"id": job_id})


@router.post(
    "/{job_id}/apply",
    response_model=APIResponse[ApplicationResponse],
    status_code=status.HTTP_201_CREATED,
)
async def apply_for_job(
    job_id: int,
    payload: ApplicationCreate,
    current_user: User = Depends(RoleRequired(["Student", "Alumni"])),
    db: AsyncSession = Depends(get_db),
):
    """Submit an application for a job posting."""
    service = ApplicationService(db)
    application = await service.apply_for_job(
        applicant_id=current_user.id, job_posting_id=job_id, application_in=payload
    )
    return APIResponse(message="Application submitted successfully", data=application)


@router.get(
    "/{job_id}/applications", response_model=APIResponse[list[ApplicationResponse]]
)
async def read_job_applications(
    job_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve all applicants for a job posting (Recruiter/Poster or Admin)."""
    service = ApplicationService(db)
    is_admin = _is_user_admin(current_user)
    applications = await service.get_job_applications(
        job_posting_id=job_id,
        user_id=current_user.id,
        is_admin=is_admin,
        skip=skip,
        limit=limit,
    )
    return APIResponse(data=applications)


@router.patch(
    "/applications/{application_id}", response_model=APIResponse[ApplicationResponse]
)
async def update_application_status(
    application_id: int,
    payload: ApplicationUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update application status (e.g., PENDING -> REVIEWING -> ACCEPTED / REJECTED)."""
    service = ApplicationService(db)
    is_admin = _is_user_admin(current_user)
    application = await service.update_application_status(
        application_id=application_id,
        user_id=current_user.id,
        application_in=payload,
        is_admin=is_admin,
    )
    return APIResponse(
        message="Application status updated successfully", data=application
    )
