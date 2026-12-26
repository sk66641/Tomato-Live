from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import UserContext, require_roles
from app.db.models import EvaluationParticipant
from app.db.session import get_db
from app.schemas import EvaluationParticipantOut, EvaluationParticipantUpdate

router = APIRouter(
    prefix="/api/admin/evaluation-participants",
    tags=["evaluation administration"],
)


def _require_open_evaluation() -> None:
    if not settings.open_evaluation:
        raise HTTPException(
            status_code=404, detail="Evaluation administration is disabled"
        )


@router.get("", response_model=list[EvaluationParticipantOut])
async def list_evaluation_participants(
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    _require_open_evaluation()
    users = await db.scalars(
        select(EvaluationParticipant).order_by(
            EvaluationParticipant.last_seen_at.desc(), EvaluationParticipant.id
        )
    )
    return list(users)


@router.patch("/{evaluation_participant_id}", response_model=EvaluationParticipantOut)
async def update_evaluation_participant(
    evaluation_participant_id: str,
    payload: EvaluationParticipantUpdate,
    user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    _require_open_evaluation()
    if (
        evaluation_participant_id == user.get("evaluation_participant_key")
        and not payload.is_active
    ):
        raise HTTPException(
            status_code=409, detail="You cannot disable your own evaluation account"
        )
    evaluation_participant = await db.get(
        EvaluationParticipant, evaluation_participant_id
    )
    if evaluation_participant is None:
        raise HTTPException(status_code=404, detail="Evaluation user not found")
    evaluation_participant.is_active = payload.is_active
    await db.commit()
    await db.refresh(evaluation_participant)
    return evaluation_participant
