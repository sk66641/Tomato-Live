from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import UserContext, require_roles
from app.db.models import Order
from app.db.session import get_db
from app.schemas import SupportAsk
from app.services.support_service import answer_question

router = APIRouter(prefix="/api/support", tags=["support"])


@router.post("/ask")
async def ask_support(
    payload: SupportAsk,
    request: Request,
    user: UserContext = Depends(require_roles("customer", "admin")),
    db: AsyncSession = Depends(get_db),
):
    order = await db.get(Order, payload.order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if user["role"] != "admin" and order.customer_id != user["id"]:
        raise HTTPException(status_code=403, detail="Not permitted to view this order")
    return await answer_question(db, request.app.state.redis, order, payload.question)
