-- Local production catalog only（工作資料庫，不發布）。由 plan 的 voice.sql 草案加 demand.text/file、take.checks/created_utc、release.complete。
PRAGMA foreign_keys=ON;
CREATE TABLE voice(
 voice_id TEXT PRIMARY KEY, locale TEXT NOT NULL, ref_sha TEXT NOT NULL,
 reference_text_sha TEXT NOT NULL, rights_ref TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE rendering(
 render_key TEXT PRIMARY KEY CHECK(length(render_key)=64),
 voice_id TEXT NOT NULL REFERENCES voice, spoken TEXT NOT NULL,
 reading TEXT NOT NULL, style TEXT NOT NULL, recipe_sha TEXT NOT NULL,
 UNIQUE(voice_id,spoken,reading,style,recipe_sha)
) WITHOUT ROWID;
CREATE TABLE demand(
 snapshot TEXT NOT NULL, study TEXT NOT NULL, kind TEXT NOT NULL,
 source_ns TEXT NOT NULL, source_id TEXT NOT NULL, reading_id TEXT NOT NULL DEFAULT '',
 role TEXT NOT NULL, purpose TEXT NOT NULL,
 text TEXT NOT NULL DEFAULT '', file TEXT NOT NULL DEFAULT '',
 source_sha TEXT NOT NULL, render_key TEXT REFERENCES rendering,
 exception TEXT, CHECK((render_key IS NULL) <> (exception IS NULL)),
 PRIMARY KEY(snapshot,study,kind,source_ns,source_id,reading_id,role,purpose)
) WITHOUT ROWID;
CREATE INDEX demand_render ON demand(render_key);
CREATE TABLE job(
 render_key TEXT PRIMARY KEY REFERENCES rendering,
 state TEXT NOT NULL CHECK(state IN ('pending','running','review','accepted','failed')),
 lease_token TEXT UNIQUE, lease_until INTEGER, worker TEXT,
 tries INTEGER NOT NULL DEFAULT 0, last_error TEXT,
 CHECK((state='running')=(lease_token IS NOT NULL)),
 CHECK((state='running')=(lease_until IS NOT NULL))
) WITHOUT ROWID;
CREATE TABLE take(
 render_key TEXT NOT NULL REFERENCES rendering, take_no INTEGER NOT NULL,
 file_sha TEXT NOT NULL CHECK(length(file_sha)=64), path TEXT NOT NULL UNIQUE,
 duration_ms INTEGER NOT NULL CHECK(duration_ms>0), bytes INTEGER NOT NULL CHECK(bytes>0),
 lips_sha TEXT, seed INTEGER NOT NULL, worker TEXT NOT NULL,
 heard TEXT, asr_match INTEGER CHECK(asr_match IN (0,1)),
 checks TEXT, created_utc TEXT,
 verdict TEXT NOT NULL CHECK(verdict IN ('pending','accepted','rejected')),
 reviewer TEXT, reason TEXT,
 CHECK(verdict<>'accepted' OR (reviewer IS NOT NULL AND reason IS NOT NULL)),
 PRIMARY KEY(render_key,take_no)
) WITHOUT ROWID;
CREATE TABLE release(
 release_id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, created_utc TEXT NOT NULL, complete INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE selection(
 release_id TEXT NOT NULL REFERENCES release, render_key TEXT NOT NULL, take_no INTEGER NOT NULL,
 PRIMARY KEY(release_id,render_key), FOREIGN KEY(render_key,take_no) REFERENCES take
) WITHOUT ROWID;
CREATE VIEW export_audio AS
 SELECT r.release_id,d.*,t.file_sha,t.path,t.duration_ms,t.bytes,t.lips_sha
 FROM release r JOIN demand d ON d.snapshot=r.snapshot
 JOIN selection s ON s.release_id=r.release_id AND s.render_key=d.render_key
 JOIN take t ON t.render_key=s.render_key AND t.take_no=s.take_no
 WHERE t.verdict='accepted';
