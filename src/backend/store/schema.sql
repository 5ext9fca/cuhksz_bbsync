CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- 全量 diff 的"本地已知"那一半。每个 entity_key 一行，永久记忆（含软删行）。
CREATE TABLE IF NOT EXISTS seen_entity (
    entity_key      TEXT PRIMARY KEY,         -- col:{cid}:{colid} / ann:{cid}:{annid}
    kind            TEXT NOT NULL,            -- 'column' | 'announcement'
    course_id       TEXT NOT NULL,
    bb_id           TEXT NOT NULL,
    due_utc         TEXT,                     -- column: grading.due（用于改期检测）
    grade_status    TEXT,                     -- column: None/NeedsGrading/Graded
    grade_score     REAL,                     -- column: 出分后非空
    payload_json    TEXT NOT NULL,            -- 展示用快照(name/title/created/...)，不进幂等键
    archived        INTEGER NOT NULL DEFAULT 0,
    first_seen_scan INTEGER,
    last_seen_scan  INTEGER,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seen_course_kind ON seen_entity(course_id, kind);

-- 通知事件状态机载体。dedup_key UNIQUE 保证去重。
CREATE TABLE IF NOT EXISTS event (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key       TEXT NOT NULL UNIQUE,
    entity_key      TEXT NOT NULL,
    event_type      TEXT NOT NULL,            -- new_assignment/deadline_changed/graded/new_announcement
    state           TEXT NOT NULL,            -- PENDING_NOTIFY/NOTIFIED/FAILED_NOTIFY
    title           TEXT NOT NULL,
    detail          TEXT,
    notify_attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at   TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_event_state ON event(state);

-- 基线按 (课程, 维度) 独立（附录 C M9）。建立前该维度只写快照不通知。
CREATE TABLE IF NOT EXISTS course_baseline (
    course_id      TEXT NOT NULL,
    dimension      TEXT NOT NULL,             -- 'columns' | 'announcements'
    established_at TEXT NOT NULL,
    PRIMARY KEY (course_id, dimension)
);

CREATE TABLE IF NOT EXISTS scan_run (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running'
);

-- 手动勾选完成（线下/纸质作业），扫描器尊重。
CREATE TABLE IF NOT EXISTS task_override (
    entity_key  TEXT PRIMARY KEY,
    manual_done INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT
);

-- 课件镜像下载登记（增量判定）。att_key = att:{cid}:{contentid}:{attid}
CREATE TABLE IF NOT EXISTS download (
    att_key          TEXT PRIMARY KEY,
    course_id        TEXT NOT NULL,
    local_path       TEXT NOT NULL,
    layout_root      TEXT,
    rule_directory   TEXT,
    discovered_for   TEXT,                    -- 探测关联时的预定目录
    src_modified_utc TEXT,
    size             INTEGER,
    status           TEXT NOT NULL DEFAULT 'done',
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_download_path ON download(local_path);

-- 当前文件已就位，旧文件尚待移入归档。
CREATE TABLE IF NOT EXISTS pending_archive (
    att_key TEXT PRIMARY KEY REFERENCES download(att_key),
    root TEXT NOT NULL,
    current_path TEXT NOT NULL,
    source TEXT NOT NULL,
    destination TEXT NOT NULL,
    identity TEXT NOT NULL
);

-- 用户手动"删除"(隐藏)的作业；可从回收站恢复。仅影响展示，不影响 diff 去重。
CREATE TABLE IF NOT EXISTS task_hidden (
    entity_key TEXT PRIMARY KEY,
    updated_at TEXT
);

-- 认证熔断状态(单行 id=1)：连续凭据失败达阈值即熔断，防学校账号锁定(附录 C.3)。
CREATE TABLE IF NOT EXISTS auth_state (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    fail_count         INTEGER NOT NULL DEFAULT 0,
    circuit_open_until TEXT
);

CREATE TABLE IF NOT EXISTS download_queue (
    id INTEGER PRIMARY KEY,
    course TEXT NOT NULL,
    filename TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting',
    written INTEGER NOT NULL DEFAULT 0,
    total INTEGER,
    error TEXT
);

CREATE TABLE IF NOT EXISTS browse_generation (
    course_id TEXT NOT NULL,
    dimension TEXT NOT NULL,
    scan_id INTEGER NOT NULL,
    PRIMARY KEY(course_id, dimension)
);

-- 原始 BB 信息与本机文件名分开保存，以便离线重新匹配规则。
CREATE TABLE IF NOT EXISTS attachment_origin (
    att_key TEXT PRIMARY KEY REFERENCES download(att_key),
    course_code TEXT NOT NULL,
    filename TEXT NOT NULL,
    ancestors TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_issue (
    scan_id INTEGER NOT NULL REFERENCES scan_run(id),
    course_id TEXT NOT NULL,
    dimension TEXT NOT NULL,
    error TEXT NOT NULL,
    PRIMARY KEY(scan_id, course_id, dimension)
);

CREATE TABLE IF NOT EXISTS online_run (
    run_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT, message TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS run_scan (
    run_id INTEGER PRIMARY KEY REFERENCES online_run(run_id),
    scan_id INTEGER UNIQUE NOT NULL REFERENCES scan_run(id)
);

CREATE TABLE IF NOT EXISTS course_mirror (
    run_id INTEGER REFERENCES online_run(run_id), course_id TEXT NOT NULL,
    course_code TEXT NOT NULL, downloaded INTEGER, copied INTEGER, archived INTEGER,
    skipped INTEGER, failed INTEGER, errors TEXT, message TEXT, last_success TEXT,
    PRIMARY KEY(run_id, course_id)
);

CREATE TABLE IF NOT EXISTS course_directory (
    id TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_scope (
    scan_id INTEGER REFERENCES scan_run(id), course_id TEXT REFERENCES course_directory(id),
    PRIMARY KEY(scan_id, course_id)
);
