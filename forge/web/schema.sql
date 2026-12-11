-- demos -> runs -> steps: one demo has one run per answer the visitor can give.
CREATE TABLE IF NOT EXISTS demos (
    id        text PRIMARY KEY,
    position  integer NOT NULL,
    title     text NOT NULL,
    intro     text NOT NULL,
    task      text NOT NULL,
    mode      text NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    demo_id     text NOT NULL REFERENCES demos (id) ON DELETE CASCADE,
    choice      text CHECK (choice IN ('yes', 'no')),  -- NULL: nothing to answer
    status      text NOT NULL,
    turns       integer NOT NULL,
    tool_calls  integer NOT NULL,
    budget      integer NOT NULL,
    threshold   integer NOT NULL,
    diff        text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (demo_id, choice)
);

CREATE TABLE IF NOT EXISTS steps (
    run_id   integer NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    n        integer NOT NULL,
    turn     integer NOT NULL,
    kind     text NOT NULL,
    title    text NOT NULL,
    explain  text NOT NULL,
    code     text NOT NULL,
    tokens   integer NOT NULL,
    messages integer NOT NULL,
    data     jsonb NOT NULL,
    PRIMARY KEY (run_id, n)
);

-- What visitors tried in "Prøv reglerne".
CREATE TABLE IF NOT EXISTS policy_checks (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tool       text NOT NULL,
    value      text NOT NULL,
    mode       text NOT NULL,
    action     text NOT NULL CHECK (action IN ('allow', 'ask', 'deny')),
    reason     text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Fingerprint of the code the recordings were made with.
CREATE TABLE IF NOT EXISTS meta (
    key   text PRIMARY KEY,
    value text NOT NULL
);
