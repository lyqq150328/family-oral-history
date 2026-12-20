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

CREATE INDEX IF NOT EXISTS idx_fragments_created_at
    ON fragments (created_at DESC, id DESC);

-- 本地配置表：保存讯飞语音听写等第三方凭据（不入库前端代码、不进版本库）
-- 键名：xfyun_app_id / xfyun_api_key / xfyun_api_secret / llm_base_url / llm_api_key / llm_model
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- 家庭注册表：每个家庭对应 data/families/family_{id}.db 一个独立的碎片数据库
-- 手机号绑定：owner_phone 仅保存已验证的大陆手机号；验证码只存哈希与过期时间
CREATE TABLE IF NOT EXISTS families (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT    NOT NULL,
    owner_phone           TEXT    NOT NULL DEFAULT '',
    phone_verified_at     TEXT    NOT NULL DEFAULT '',
    phone_code_hash       TEXT    NOT NULL DEFAULT '',
    phone_code_expires_at TEXT    NOT NULL DEFAULT '',
    phone_code_sent_at    TEXT    NOT NULL DEFAULT '',
    created_at            TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
