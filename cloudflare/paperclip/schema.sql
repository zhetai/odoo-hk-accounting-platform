CREATE TABLE IF NOT EXISTS assets (
    key TEXT PRIMARY KEY,
    bid_id TEXT NOT NULL,
    original_name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    uploaded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_bid_id ON assets (bid_id);
CREATE INDEX IF NOT EXISTS idx_assets_uploaded_at ON assets (uploaded_at);
