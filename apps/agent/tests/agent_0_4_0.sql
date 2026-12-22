-- Dump of a lead store written by outreel-agent 0.4.0.
BEGIN TRANSACTION;
CREATE TABLE drafts (
	id INTEGER NOT NULL, 
	lead_id INTEGER NOT NULL, 
	subject VARCHAR(200) NOT NULL, 
	body TEXT NOT NULL, 
	demo_path VARCHAR(2000), 
	status VARCHAR(20) NOT NULL, 
	reason VARCHAR(500), 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(lead_id) REFERENCES leads (id), 
	CONSTRAINT ck_status CHECK (status IN ('pending', 'approved', 'rejected'))
);
INSERT INTO "drafts" VALUES(1,1,'Hello','Body',NULL,'pending',NULL,'2026-12-22 11:46:52.746379','2026-12-22 11:46:52.746379');
CREATE TABLE leads (
	id INTEGER NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	website VARCHAR(2000) NOT NULL, 
	domain VARCHAR(253) NOT NULL, 
	email VARCHAR(320), 
	niche VARCHAR(100), 
	state VARCHAR(20) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_state CHECK (state IN ('new', 'enriched', 'skipped', 'qualified', 'demoed', 'drafted', 'approved', 'rejected', 'sent', 'replied', 'won', 'lost', 'unsubscribed'))
);
INSERT INTO "leads" VALUES(1,'Acme Shop','acme.example','acme.example','hello@acme.example',NULL,'drafted','2026-12-22 11:46:52.743240');
INSERT INTO "leads" VALUES(2,'Bottle Co','bottle.example','bottle.example',NULL,NULL,'new','2026-12-22 11:46:52.743305');
CREATE TABLE state_changes (
	id INTEGER NOT NULL, 
	lead_id INTEGER NOT NULL, 
	from_state VARCHAR(20), 
	to_state VARCHAR(20) NOT NULL, 
	at DATETIME NOT NULL, 
	note VARCHAR(500), 
	PRIMARY KEY (id), 
	FOREIGN KEY(lead_id) REFERENCES leads (id), 
	CONSTRAINT ck_from_state CHECK (from_state IN ('new', 'enriched', 'skipped', 'qualified', 'demoed', 'drafted', 'approved', 'rejected', 'sent', 'replied', 'won', 'lost', 'unsubscribed')), 
	CONSTRAINT ck_to_state CHECK (to_state IN ('new', 'enriched', 'skipped', 'qualified', 'demoed', 'drafted', 'approved', 'rejected', 'sent', 'replied', 'won', 'lost', 'unsubscribed'))
);
INSERT INTO "state_changes" VALUES(1,1,NULL,'new','2026-12-22 11:46:52.743240','imported');
INSERT INTO "state_changes" VALUES(2,2,NULL,'new','2026-12-22 11:46:52.743305','imported');
INSERT INTO "state_changes" VALUES(3,1,'new','drafted','2026-12-22 11:46:52.747177','draft 1 written');
CREATE TABLE suppressions (
	id INTEGER NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	value VARCHAR(320) NOT NULL, 
	reason VARCHAR(500), 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_kind CHECK (kind IN ('email', 'domain')), 
	UNIQUE (value)
);
INSERT INTO "suppressions" VALUES(1,'email','stop@other.example','asked','2026-12-22 11:46:52.748732');
CREATE UNIQUE INDEX ix_leads_domain ON leads (domain);
CREATE INDEX ix_leads_state ON leads (state);
CREATE INDEX ix_state_changes_lead_id ON state_changes (lead_id);
CREATE TRIGGER state_changes_no_update BEFORE UPDATE ON state_changes BEGIN SELECT RAISE(ABORT, 'state_changes is append-only'); END;
CREATE TRIGGER state_changes_no_delete BEFORE DELETE ON state_changes BEGIN SELECT RAISE(ABORT, 'state_changes is append-only'); END;
CREATE INDEX ix_drafts_lead_id ON drafts (lead_id);
CREATE INDEX ix_drafts_status ON drafts (status);
COMMIT;
