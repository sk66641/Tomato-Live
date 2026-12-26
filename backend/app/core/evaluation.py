import hashlib
import hmac
import uuid


EVALUATION_WORKSPACE_IDS = {
    "customer": "00000000-0000-4000-8000-000000000001",
    "restaurant": "00000000-0000-4000-8000-000000000002",
    "rider": "00000000-0000-4000-8000-000000000003",
    "admin": "00000000-0000-4000-8000-000000000004",
}

EVALUATION_RESTAURANT_ID = EVALUATION_WORKSPACE_IDS["restaurant"]
EVALUATION_RIDER_ID = EVALUATION_WORKSPACE_IDS["rider"]
EVALUATION_SECOND_RESTAURANT_ID = "00000000-0000-4000-8000-000000000005"
EVALUATION_MENU_ITEM_IDS = (
    "00000000-0000-4000-8000-000000000011",
    "00000000-0000-4000-8000-000000000012",
    "00000000-0000-4000-8000-000000000013",
)

EVALUATION_LOCATION = (12.9716, 77.5946)


def evaluation_participant_key(subject: str, secret: str) -> str:
    return hmac.new(
        secret.encode(), subject.encode(), hashlib.sha256
    ).hexdigest()


def evaluation_workspace_ids_for_user(subject: str, secret: str) -> dict[str, str]:
    workspace_ids = EVALUATION_WORKSPACE_IDS.copy()
    workspace_ids["customer"] = str(
        uuid.UUID(evaluation_participant_key(subject, secret)[:32])
    )
    return workspace_ids
