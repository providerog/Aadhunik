import hashlib
import json
import re
import sqlite3

from mapping import require

LINK = re.compile(r"https://t\.me/c/([1-9]\d{0,11})/([1-9]\d{0,9})(?:\?single)?")
ACTIVE = ("Queued", "Processing", "Uploading", "Link generated", "Publishing")


class Store:
    def __init__(self, path):
        self.sql = sqlite3.connect(path)
        self.sql.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,status TEXT,data TEXT);
        CREATE TABLE IF NOT EXISTS receipts(
            job INTEGER UNIQUE, bot TEXT, uid INTEGER, db INTEGER, ids TEXT, digest TEXT,
            UNIQUE(db,ids));
        CREATE TABLE IF NOT EXISTS events(at TEXT DEFAULT CURRENT_TIMESTAMP, job INTEGER,status TEXT,reason TEXT);
        """)
        for j in self.find("Processing", "Uploading", "Publishing"):
            if j["status"] == "Processing":
                self.save(j, "Queued")
            else:
                self.save(j, "Uncertain", "restart during " + j["status"])

    def get(self, key, default=None):
        row = self.sql.execute(
            "SELECT value FROM settings WHERE key=?", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.sql:
            self.sql.execute(
                "INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value))
            )

    def cancel_requested_update(self):
        with self.sql:
            self.sql.execute("BEGIN IMMEDIATE")
            update = self.get("update", {})
            require(
                update.get("state") == "requested",
                "Only a waiting update can be cancelled",
            )
            self.sql.execute(
                "INSERT OR REPLACE INTO settings VALUES('update', ?)", (json.dumps({}),)
            )

    def find(self, *states):
        marks = ",".join("?" for _ in states)
        return [
            json.loads(r[0])
            for r in self.sql.execute(
                f"SELECT data FROM jobs WHERE status IN ({marks}) ORDER BY id", states
            )
        ]

    def job(self, i):
        row = self.sql.execute("SELECT data FROM jobs WHERE id=?", (i,)).fetchone()
        require(row, "unknown job")
        return json.loads(row[0])

    def save(self, j, status, reason="", *, uploaded=False):
        with self.sql:
            if uploaded:
                self.receipt(j, record=True)
            if not j.get("id"):
                j["id"] = self.sql.execute("INSERT INTO jobs DEFAULT VALUES").lastrowid
            self.sql.execute(
                "UPDATE jobs SET status=?,data=? WHERE id=?",
                (status, json.dumps(dict(j, status=status, reason=reason)), j["id"]),
            )
            self.sql.execute(
                "INSERT INTO events(job,status,reason) VALUES(?,?,?)",
                (j["id"], status, reason),
            )

        j.update(status=status, reason=reason)

    def receipt(self, j, *, record=False):
        digest = j["digest"]
        if j.get("transfer_hashes") is not None:
            digest = hashlib.sha256(
                json.dumps(
                    [digest, j["transfer_hashes"], j.get("uploaded_identity")],
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
        values = (
            j["id"],
            j["bot"],
            j["uid"],
            j["db"],
            json.dumps(j["uploads"]),
            digest,
        )
        if record:
            self.sql.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?)", values)
        row = self.sql.execute(
            "SELECT job,bot,uid,db,ids,digest FROM receipts WHERE job=?", (j["id"],)
        ).fetchone()
        require(row == values, "upload receipt mismatch")

    def check_recovery(self, j, ids, dates):
        events = self.sql.execute(
            """SELECT status, unixepoch(at) FROM events
               WHERE job=? AND status IN ('Uploading','Uncertain')
               ORDER BY rowid DESC LIMIT 2""",
            (j["id"],),
        ).fetchall()
        require(
            len(events) == 2 and [row[0] for row in events] == ["Uncertain", "Uploading"]
            and all(date is not None and events[1][1] <= date <= events[0][1] for date in dates),
            "DB messages are outside this job's upload window",
        )
        used = self.sql.execute(
            "SELECT ids FROM receipts WHERE db=?", (j["db"],)
        )
        require(
            not any(set(ids).intersection(json.loads(row[0])) for row in used),
            "DB messages already belong to an upload receipt",
        )

    def enqueue(self, links, config):
        require(
            config.dest is not None and config.sources,
            "set /source and /destination first",
        )
        bot = self.get("selected")
        require(bot in self.get("bots", {}), "use /filebot use first")
        uid, db = self.get("bots")[bot]
        require(config.bindings.get(bot) == [uid, db], "binding changed")
        require(1 <= len(links) <= 50, "send 1–50 links")
        posts = []
        for url in links:
            match = LINK.fullmatch(url)
            require(match, "expected https://t.me/c/1234567890/42")
            channel, mid = map(int, match.groups())
            src = -1000000000000 - channel
            require(
                src in config.sources and mid < 2**31,
                "source or message not authorized",
            )
            posts.append((src, mid))
        result = []
        for src, mid in posts:
            row = self.sql.execute(
                """SELECT DISTINCT jobs.id FROM jobs,json_each(data,'$.members') m
                WHERE status!='Cancelled' AND json_extract(data,'$.src')=? AND m.value=?
                AND json_extract(data,'$.dest')=?""",
                (src, mid, config.dest),
            ).fetchone()
            if row:
                result.append(f"duplicate #{row[0]}")
                continue
            j = {
                "src": src,
                "mid": mid,
                "members": [mid],
                "bot": bot,
                "uid": uid,
                "db": db,
                "dest": config.dest,
                "position": config.position,
                "uploads": [],
                "published": [],
                "token": None,
                "link": None,
            }
            self.save(j, "Queued")
            result.append(f"#{j['id']}")
        return " ".join(result)
