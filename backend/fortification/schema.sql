PRAGMA foreign_keys = ON;

CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE standard_document (
    id TEXT PRIMARY KEY, code TEXT NOT NULL, edition TEXT NOT NULL,
    title TEXT NOT NULL, file_sha256 TEXT NOT NULL, original_path TEXT NOT NULL,
    admin_vintage TEXT NOT NULL, source_note TEXT NOT NULL
);
CREATE TABLE source_page (
    document_id TEXT NOT NULL REFERENCES standard_document(id),
    pdf_page INTEGER NOT NULL CHECK(pdf_page > 0), printed_page TEXT NOT NULL,
    section TEXT NOT NULL, extracted_text TEXT NOT NULL,
    PRIMARY KEY(document_id, pdf_page)
);
-- Candidate extraction is deliberately separate from the active location library.
CREATE TABLE extracted_row (
    id INTEGER PRIMARY KEY, document_id TEXT NOT NULL, pdf_page INTEGER NOT NULL,
    table_no INTEGER NOT NULL, province_hint TEXT NOT NULL,
    raw_fragment TEXT NOT NULL, pga_ii_g REAL NOT NULL, tg_ii_s REAL NOT NULL,
    review_status TEXT NOT NULL CHECK(review_status IN ('structure_checked','source_checked','source_exception','duplicate')),
    location_id TEXT,
    province TEXT NOT NULL, prefecture TEXT NOT NULL, county TEXT NOT NULL, town TEXT NOT NULL,
    check_note TEXT NOT NULL,
    FOREIGN KEY(document_id, pdf_page) REFERENCES source_page(document_id, pdf_page)
);
CREATE TABLE location_parameter (
    id TEXT PRIMARY KEY, document_id TEXT NOT NULL, pdf_page INTEGER NOT NULL,
    clause TEXT NOT NULL, province TEXT NOT NULL, prefecture TEXT NOT NULL DEFAULT '',
    county TEXT NOT NULL, town TEXT NOT NULL DEFAULT '', original_name TEXT NOT NULL,
    admin_vintage TEXT NOT NULL,
    applicability TEXT NOT NULL CHECK(applicability IN ('township_seat','county_center','city_seat')),
    pga_ii_g REAL NOT NULL CHECK(pga_ii_g > 0),
    tg_ii_s REAL NOT NULL CHECK(tg_ii_s IN (0.35,0.40,0.45)),
    intensity INTEGER CHECK(intensity BETWEEN 6 AND 9),
    design_group INTEGER CHECK(design_group BETWEEN 1 AND 3),
    review_status TEXT NOT NULL CHECK(review_status IN ('source_checked','structure_checked','retired')),
    checked_by TEXT NOT NULL, check_note TEXT NOT NULL,
    FOREIGN KEY(document_id, pdf_page) REFERENCES source_page(document_id, pdf_page),
    UNIQUE(document_id, province, prefecture, county, town, applicability)
);
CREATE INDEX location_lookup ON location_parameter(province,county,town,applicability);
CREATE INDEX extracted_lookup ON extracted_row(province,county,town);
CREATE TABLE extraction_audit (
    id INTEGER PRIMARY KEY, document_id TEXT NOT NULL REFERENCES standard_document(id),
    audit_kind TEXT NOT NULL, province TEXT NOT NULL, pdf_page INTEGER NOT NULL,
    details_json TEXT NOT NULL
);
CREATE TABLE source_section (
    document_id TEXT NOT NULL REFERENCES standard_document(id),
    section TEXT NOT NULL, province TEXT NOT NULL, first_page INTEGER NOT NULL,
    last_page INTEGER NOT NULL,
    PRIMARY KEY(document_id,section,province)
);
-- Each alias targets one versioned source record; no fuzzy/global name substitution.
CREATE TABLE place_alias (
    id INTEGER PRIMARY KEY, location_id TEXT NOT NULL REFERENCES location_parameter(id),
    alias_province TEXT NOT NULL, alias_prefecture TEXT NOT NULL DEFAULT '',
    alias_county TEXT NOT NULL, alias_town TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL, checked_by TEXT NOT NULL
);
CREATE TABLE rule (
    id TEXT PRIMARY KEY, document_id TEXT NOT NULL, pdf_page INTEGER NOT NULL,
    clause TEXT NOT NULL, source_kind TEXT NOT NULL
        CHECK(source_kind IN ('normative','informational','commentary')),
    name TEXT NOT NULL, payload_json TEXT NOT NULL,
    FOREIGN KEY(document_id, pdf_page) REFERENCES source_page(document_id, pdf_page)
);
-- Reserved for genuine zoning geometry, never administrative boundaries.
CREATE TABLE spatial_zone (
    id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES standard_document(id),
    map_ref TEXT NOT NULL, geometry_geojson TEXT NOT NULL, crs TEXT NOT NULL,
    pga_ii_g REAL, tg_ii_s REAL, boundary_rule TEXT NOT NULL,
    authority TEXT NOT NULL, source_hash TEXT NOT NULL,
    review_status TEXT NOT NULL CHECK(review_status IN ('pending_review','source_checked'))
);
CREATE TABLE match_run (
    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, engine_version TEXT NOT NULL,
    dataset_version TEXT NOT NULL, request_sha256 TEXT NOT NULL,
    request_json TEXT NOT NULL, result_json TEXT NOT NULL
);
