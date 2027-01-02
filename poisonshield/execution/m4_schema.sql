-- One local wallet store per isolated installation.
CREATE TABLE IF NOT EXISTS reviews (
    rid TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    session TEXT NOT NULL,
    instance TEXT NOT NULL,
    sender TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('NEEDS_CHECK', 'READY', 'APPROVED', 'CANCELLED',
                                        'EXPIRED', 'STALE', 'CLAIMED')),
    request_json TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    needs_check INTEGER NOT NULL CHECK (needs_check IN (0, 1)),
    verified_ref TEXT,
    approval_id TEXT UNIQUE,
    created REAL NOT NULL,
    expires REAL NOT NULL CHECK (expires > created),
    CHECK (state NOT IN ('APPROVED', 'CLAIMED') OR approval_id IS NOT NULL),
    CHECK (state NOT IN ('READY', 'APPROVED', 'CLAIMED') OR needs_check = 0 OR verified_ref IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_review
    ON reviews (owner, session, instance) WHERE state IN ('NEEDS_CHECK', 'READY', 'APPROVED');

CREATE TABLE IF NOT EXISTS executions (
    xid TEXT PRIMARY KEY,
    rid TEXT UNIQUE NOT NULL REFERENCES reviews (rid),
    instance TEXT NOT NULL,
    chain_id INTEGER NOT NULL,
    sender TEXT NOT NULL,
    nonce TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('UNKNOWN', 'PENDING', 'CONFIRMED', 'FAILED')),
    tx_hash TEXT,
    block_number INTEGER,
    reason TEXT,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    UNIQUE (instance, chain_id, sender, nonce),
    CHECK (outcome NOT IN ('CONFIRMED', 'FAILED') OR (tx_hash IS NOT NULL AND block_number IS NOT NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS one_unresolved_sender
    ON executions (instance, chain_id, sender) WHERE outcome IN ('UNKNOWN', 'PENDING');

CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY,
    at_utc REAL NOT NULL,
    rid TEXT NOT NULL REFERENCES reviews (rid),
    event TEXT NOT NULL
);

-- A slow assessment cannot replace a newer review started in the same session.
CREATE TABLE IF NOT EXISTS review_slots (
    owner TEXT NOT NULL,
    session TEXT NOT NULL,
    instance TEXT NOT NULL,
    latest_rid TEXT NOT NULL,
    PRIMARY KEY (owner, session, instance)
);
