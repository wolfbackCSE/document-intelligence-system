"""Durable job queue in the database: atomic claims, leases, retries with backoff, crash recovery."""
import json
import time

from . import db
from .config import settings


def enqueue(conn, document_id, run, kind, payload=None, priority=5):
    conn.execute("INSERT INTO jobs(document_id, run, kind, payload, priority) VALUES (?,?,?,?,?)",
                 (document_id, run, kind, json.dumps(payload or {}), priority))


def claim(worker):
    now = time.time()
    c = db.connect()
    # Cheap unlocked look first, so idle workers never take the write lock.
    if not c.execute("SELECT 1 FROM jobs WHERE (state='queued' AND run_after<=?) OR (state='running' AND lease_until<?) LIMIT 1", (now, now)).fetchone():
        return None
    with db.tx() as c:
        j = c.execute(
            "UPDATE jobs SET state='running', attempts=attempts+1, worker=?, lease_until=? WHERE id=("
            " SELECT id FROM jobs WHERE (state='queued' AND run_after<=?) OR (state='running' AND lease_until<?) ORDER BY priority, id LIMIT 1) RETURNING *",
            (worker, now + settings.job_timeout_s + 30, now, now)).fetchone()
    return dict(j, payload=json.loads(j["payload"])) if j else None


def owns(conn, job):
    """False if the lease was lost to another worker or the document was reprocessed meanwhile."""
    r = conn.execute("SELECT j.state, j.worker, j.attempts, d.run FROM jobs j JOIN documents d ON d.id=j.document_id WHERE j.id=?", (job["id"],)).fetchone()
    return bool(r and r["state"] == "running" and r["worker"] == job["worker"] and r["attempts"] == job["attempts"] and r["run"] == job["run"])


def done(conn, job):
    conn.execute("UPDATE jobs SET state='done', lease_until=NULL WHERE id=?", (job["id"],))


def fail(job, code, message, permanent=False):
    """Retry later, or fail the document once attempts are used up."""
    with db.tx() as c:
        if not owns(c, job):
            return
        if not permanent and job["attempts"] < settings.max_attempts:
            c.execute("UPDATE jobs SET state='queued', run_after=?, lease_until=NULL, error=? WHERE id=?",
                      (time.time() + 2 ** job["attempts"], message[:500], job["id"]))
            db.log(c, job["document_id"], "job_retry", {"job": job["kind"], "attempt": job["attempts"], "error": message[:300]})
            return
        c.execute("UPDATE jobs SET state='failed', lease_until=NULL, error=? WHERE id=?", (message[:500], job["id"]))
        c.execute("DELETE FROM jobs WHERE document_id=? AND run=? AND state='queued'", (job["document_id"], job["run"]))
        c.execute("UPDATE documents SET status='failed', error_code=?, error=?, finished_at=? WHERE id=?",
                  (code, message[:500], time.time(), job["document_id"]))
        db.log(c, job["document_id"], "failed", {"code": code, "error": message[:300]})


def release(worker):
    """Give back the jobs of a worker process that died."""
    with db.tx() as c:
        c.execute("UPDATE jobs SET lease_until=0 WHERE state='running' AND worker=?", (worker,))
