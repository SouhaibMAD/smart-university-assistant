"""Non-régression : list_unanswered_questions doit lister toutes les questions sans réponse."""

import uuid
from datetime import datetime, timedelta, timezone

from app.db import crud
from app.db.session import SessionLocal


def test_list_unanswered_questions_returns_all_unanswered_of_same_user():
    db = SessionLocal()
    user = crud.create_user(db, f"unanswered_{uuid.uuid4().hex[:8]}", "x")
    conv_ids: list[int] = []
    try:
        for i, answered in enumerate([False, False, False, True]):
            conv = crud.create_conversation(db, user.id, f"unanswered-test-{i}")
            conv_ids.append(conv.id)
            crud.add_message(db, conv.id, "user", f"question {i}")
            crud.add_message(db, conv.id, "assistant", f"réponse {i}", answered=answered)

        since = datetime.now(timezone.utc) - timedelta(days=1)
        found = {m.conversation_id for m in crud.list_unanswered_questions(db, since)}

        # On ne regarde que nos conversations : la base de dev contient d'autres données.
        assert found & set(conv_ids) == set(conv_ids[:3])
    finally:
        for conv_id in conv_ids:
            crud.delete_conversation(db, conv_id)
        db.delete(user)
        db.commit()
        db.close()
