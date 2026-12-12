-- demos -> runs -> steps: one demo has one run per answer the visitor can give.
CREATE TABLE IF NOT EXISTS demos (
    id        TEXT PRIMARY KEY,
    position  INTEGER NOT NULL,
    title     TEXT NOT NULL,
    intro     TEXT NOT NULL,
    task      TEXT NOT NULL,
    mode      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    demo_id     TEXT NOT NULL REFERENCES demos (id) ON DELETE CASCADE,
    choice      TEXT CHECK (choice IN ('yes', 'no')),  -- NULL: nothing to answer
    status      TEXT NOT NULL,
    turns       INTEGER NOT NULL,
    tool_calls  INTEGER NOT NULL,
    budget      INTEGER NOT NULL,
    threshold   INTEGER NOT NULL,
    diff        TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_run_per_answer ON runs (demo_id, coalesce(choice, ''));

CREATE TABLE IF NOT EXISTS steps (
    run_id   INTEGER NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    n        INTEGER NOT NULL,
    turn     INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    title    TEXT NOT NULL,
    explain  TEXT NOT NULL,
    code     TEXT NOT NULL,
    tokens   INTEGER NOT NULL,
    messages INTEGER NOT NULL,
    data     TEXT NOT NULL,  -- JSON
    PRIMARY KEY (run_id, n)
);

-- What visitors tried in "Prøv reglerne".
CREATE TABLE IF NOT EXISTS policy_checks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tool       TEXT NOT NULL,
    value      TEXT NOT NULL,
    mode       TEXT NOT NULL,
    action     TEXT NOT NULL CHECK (action IN ('allow', 'ask', 'deny')),
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Fingerprint of the code the recordings were made with.
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
