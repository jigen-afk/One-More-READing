import hashlib
import json
from datetime import UTC, datetime
from time import time
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    and_,
    delete,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

metadata = MetaData()
runs = Table(
    "agent_runs", metadata,
    Column("id", String(32), primary_key=True),
    Column("owner_id", String(128), nullable=False),
    Column("user_event_id", String(128), nullable=False),
    Column("active_key", String(64), unique=True),
    Column("topic_id", String(128)),
    Column("status", String(32), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("created", String(40), nullable=False),
    Column("lease_token", String(32)),
    Column("lease_until", Float),
    Column("request", JSON, nullable=False),
    Column("continuation", JSON),
    Column("result", JSON),
    Column("outcome", String(32)),
    Column("clarification", String(2000)),
    Column("trace", JSON),
    UniqueConstraint("owner_id", "user_event_id"),
)
checkpoints = Table(
    "review_checkpoints", metadata,
    Column("run_id", String(32), ForeignKey("agent_runs.id", ondelete="CASCADE"), primary_key=True),
    Column("state", JSON, nullable=False),
)
TERMINAL = {"completed", "failed", "cancelled"}


class RunConflict(Exception):
    pass


class RunStore:
    def __init__(self, engine, owner_transaction=None):
        self.engine = engine
        self.owner_transaction = owner_transaction

    def initialize(self):
        metadata.create_all(self.engine)

    def get(self, owner, run_id):
        with self.engine.connect() as conn:
            return conn.execute(select(runs).where(
                runs.c.owner_id == owner, runs.c.id == run_id
            )).mappings().first()

    def list(self, owner, topic_id=None):
        query = select(runs).where(runs.c.owner_id == owner)
        if topic_id:
            query = query.where(runs.c.topic_id == topic_id)
        with self.engine.connect() as conn:
            return conn.execute(query.order_by(runs.c.created.desc()).limit(100)).mappings().all()

    def create(self, owner, request, versioned_config, require_topic=None, *, event_input=None):
        topic_id = request["topic_id"]
        event_id = request["user_event_id"]
        fingerprint = hashlib.sha256(json.dumps(event_input or request, sort_keys=True).encode()).hexdigest()
        session = hashlib.sha256(f"{owner}\0{topic_id or ''}".encode()).hexdigest()
        run_id = uuid4().hex
        try:
            transaction = self.owner_transaction(owner) if require_topic and self.owner_transaction else self.engine.begin()
            with transaction as conn:
                if topic_id and require_topic:
                    require_topic(conn, owner, topic_id)
                conn.execute(insert(runs).values(
                    id=run_id, owner_id=owner, user_event_id=event_id, active_key=session,
                    topic_id=topic_id, status="queued", revision=1,
                    created=datetime.now(UTC).isoformat(),
                    request={"input": request, "config": versioned_config, "fingerprint": fingerprint},
                ))
        except IntegrityError:
            with self.engine.connect() as conn:
                previous = conn.execute(select(runs).where(
                    runs.c.owner_id == owner, runs.c.user_event_id == event_id
                )).mappings().first()
            if previous and (previous["request"].get("fingerprint") == fingerprint
                             or previous["request"]["input"] == request):
                return previous
            if previous:
                raise RunConflict("同一用户事件已经提交了不同的内容。") from None
            raise RunConflict("该议题已有运行中的回顾。") from None
        return self.get(owner, run_id)

    @staticmethod
    def delete_topic_history(conn, owner, topic_id):
        own_runs = (runs.c.owner_id == owner, runs.c.topic_id == topic_id)
        conn.execute(delete(checkpoints).where(checkpoints.c.run_id.in_(select(runs.c.id).where(*own_runs))))
        conn.execute(delete(runs).where(*own_runs))

    def claim(self):
        now = time()
        available = or_(
            runs.c.status == "queued",
            and_(runs.c.status == "running", runs.c.lease_until < now),
        )
        with self.engine.begin() as conn:
            row = conn.execute(select(runs).where(available)
                               .order_by(runs.c.created).limit(1)).mappings().first()
            if row is None:
                return None
            token = uuid4().hex
            revision = row["revision"] + 1
            changed = conn.execute(update(runs).where(
                runs.c.id == row["id"], runs.c.revision == row["revision"], available,
            ).values(status="running", revision=revision,
                     lease_token=token, lease_until=now + 95))
            if changed.rowcount != 1:
                return None
            return dict(row, status="running", revision=revision, lease_token=token)

    def current(self, row):
        current = self.get(row["owner_id"], row["id"])
        return bool(current and current["status"] == "running"
                    and current["lease_token"] == row["lease_token"])

    def load_checkpoint(self, row):
        with self.engine.connect() as conn:
            return conn.execute(select(checkpoints.c.state).join(runs).where(
                runs.c.id == row["id"], runs.c.owner_id == row["owner_id"],
                runs.c.status == "running", runs.c.lease_token == row["lease_token"],
            )).scalar_one_or_none()

    def save_checkpoint(self, row, state):
        with self.engine.begin() as conn:
            held = conn.execute(update(runs).where(
                runs.c.id == row["id"], runs.c.owner_id == row["owner_id"],
                runs.c.status == "running", runs.c.lease_token == row["lease_token"],
            ).values(revision=runs.c.revision))
            if held.rowcount != 1:
                return False
            conn.execute(delete(checkpoints).where(checkpoints.c.run_id == row["id"]))
            conn.execute(insert(checkpoints).values(run_id=row["id"], state=state))
        return True

    def finish(self, row, *, status, result=None, outcome=None, clarification=None, trace=None,
               evidence_is_valid=None):
        transaction = (self.owner_transaction(row["owner_id"]) if self.owner_transaction
                       else self.engine.begin())
        with transaction as conn:
            if result and evidence_is_valid and any(not evidence_is_valid(row["owner_id"], item)
                                                   for item in result.get("evidence", [])):
                result = {"answer": "", "evidence": [], "citations": [], "receipt": None,
                          "external_material": [], "limitation": "来源已变更，请重新回顾。"}
                outcome = "partial"
            changed = conn.execute(update(runs).where(
                runs.c.id == row["id"], runs.c.lease_token == row["lease_token"],
                runs.c.status == "running",
            ).values(
                status=status, result=result, outcome=outcome, clarification=clarification,
                revision=runs.c.revision + 1, lease_token=None, lease_until=None, trace=trace,
                active_key=None if status in TERMINAL else row["active_key"],
            ))
            if changed.rowcount:
                conn.execute(delete(checkpoints).where(checkpoints.c.run_id == row["id"]))

    def cancel(self, owner, run_id):
        with self.engine.begin() as conn:
            changed = conn.execute(update(runs).where(
                runs.c.owner_id == owner, runs.c.id == run_id, runs.c.status.not_in(TERMINAL),
            ).values(status="cancelled", active_key=None, revision=runs.c.revision + 1))
            if changed.rowcount:
                conn.execute(delete(checkpoints).where(checkpoints.c.run_id == run_id))
        return self.get(owner, run_id)

    def resume(self, owner, run_id, revision, user_event_id, answer):
        row = self.get(owner, run_id)
        if row is None:
            return None
        continuation = {"user_event_id": user_event_id, "answer": answer, "revision": revision}
        if row["continuation"] == continuation:
            return row
        if row["continuation"]:
            raise RunConflict("本轮已使用一次澄清，请开启新一轮。")
        with self.engine.begin() as conn:
            changed = conn.execute(update(runs).where(
                runs.c.owner_id == owner, runs.c.id == run_id,
                runs.c.status == "waiting_user", runs.c.revision == revision,
            ).values(status="queued", clarification=None, continuation=continuation,
                     revision=revision + 1))
            if changed.rowcount != 1:
                raise RunConflict("运行状态已更新，请刷新后继续。")
        return self.get(owner, run_id)

    def invalidate(self, conn, owner, annotation_id):
        for row in conn.execute(select(runs.c.id, runs.c.result, runs.c.request).where(
            runs.c.owner_id == owner, runs.c.status == "completed",
            runs.c.result.is_not(None),
        )).mappings():
            result = row["result"] or {}
            evidence = result.get("evidence", [])
            saved_here = (result.get("receipt") or {}).get("note_id") == annotation_id
            if saved_here or any(item.get("annotation_id") == annotation_id for item in evidence):
                request = row["request"]
                if saved_here:
                    request = {**request, "input": {**request["input"], "question": "保存的笔记已变更。"}}
                conn.execute(update(runs).where(runs.c.id == row["id"]).values(
                    result={"answer": "", "evidence": [], "citations": [],
                            "receipt": None, "external_material": [],
                            "limitation": "来源已更新或不可用，请重新回顾。"}, request=request,
                    outcome="partial", revision=runs.c.revision + 1,
                ))

    def release(self, row):
        with self.engine.begin() as conn:
            conn.execute(update(runs).where(
                runs.c.id == row["id"], runs.c.lease_token == row["lease_token"],
                runs.c.status == "running",
            ).values(status="queued", lease_token=None, lease_until=None,
                     revision=runs.c.revision + 1))
