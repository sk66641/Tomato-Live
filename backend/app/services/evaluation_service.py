from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.db.models import EvaluationParticipant
from app.db.session import SessionLocal


async def ensure_evaluation_participant_active(user_key: str) -> None:
    async with SessionLocal() as db:
        evaluation_participant = await db.get(EvaluationParticipant, user_key)
        if evaluation_participant is None:
            evaluation_participant = EvaluationParticipant(
                id=user_key,
                display_name=f"Evaluation participant {user_key[:8]}",
                is_active=True,
            )
            db.add(evaluation_participant)
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                evaluation_participant = await db.get(EvaluationParticipant, user_key)
                if evaluation_participant is None:
                    raise
        if not evaluation_participant.is_active:
            raise HTTPException(
                status_code=403,
                detail="Evaluation account access is disabled by an administrator",
            )

        now = datetime.now(timezone.utc)
        last_seen = evaluation_participant.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        if (now - last_seen).total_seconds() >= 60:
            evaluation_participant.last_seen_at = now
            await db.commit()
