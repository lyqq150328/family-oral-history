-- 家声 · 家族口述史 MVP
-- 声音碎片表：一条记录对应一段待整理的口述录音。

CREATE TABLE IF NOT EXISTS fragments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    audio_path  TEXT    NOT NULL DEFAULT '',
    transcript  TEXT    NOT NULL DEFAULT '',
    speaker     TEXT    NOT NULL DEFAULT '',
    perspective TEXT    NOT NULL DEFAULT '',
    dialect     TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_fragments_speaker
    ON fragments (speaker, created_at, id);

CREATE INDEX IF NOT EXISTS idx_fragments_perspective
    ON fragments (perspective, created_at, id);
