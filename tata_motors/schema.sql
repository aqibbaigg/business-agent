-- Tata Motors module — database schema "tata_market" (separate from the grocery agent's schemas).
-- Fully rebuilt by tata_motors/load_db.py from the verified files in TATA_RAW_DIR/extracted/; the
-- downloaded filings (with sha256 in the download logs) stay the system of record.
-- Units: vehicles (wholesale = dispatches to dealers); money in INR crore.

DROP SCHEMA IF EXISTS tata_market CASCADE;
CREATE SCHEMA tata_market;

CREATE TABLE tata_market.companies (
    symbol       TEXT PRIMARY KEY,                -- TATA = Tata Motors (TMPV + TMCV after the Oct 2025 split)
    company      TEXT NOT NULL,
    vehicles     TEXT NOT NULL,                   -- what the company sells, in its own segments
    listed_from  DATE,                            -- first month its filings can exist on NSE
    note         TEXT
);

CREATE TABLE tata_market.measures (
    symbol      TEXT NOT NULL REFERENCES tata_market.companies (symbol),
    measure     TEXT NOT NULL,
    definition  TEXT NOT NULL,                    -- the printed rows it comes from
    PRIMARY KEY (symbol, measure)
);

CREATE TABLE tata_market.wholesale_monthly (
    symbol    TEXT NOT NULL,
    month     DATE NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    measure   TEXT NOT NULL,
    units     INTEGER CHECK (units >= 0),
    status    TEXT NOT NULL CHECK (status IN ('verified', 'single', 'conflict', 'derived', 'incomplete',
                                              'missing', 'not reported', 'not listed')),
    source    TEXT,                               -- the reading kept: release, release_ly, siam, prose, derived
    readings  TEXT,                               -- every reading of that month, e.g. 'release=1787; release_ly=1734'
    note      TEXT,
    PRIMARY KEY (symbol, month, measure),
    FOREIGN KEY (symbol, measure) REFERENCES tata_market.measures (symbol, measure),
    -- a value exactly when the month was read; 'incomplete' = a SIAM row unreadable (value too low)
    CHECK ((units IS NULL) = (status IN ('missing', 'not reported', 'not listed')))
);

CREATE TABLE tata_market.siam_model_groups (      -- Tata's own SIAM reports: monthly Apr 2015 - Mar 2020, quarterly after
    period_type   TEXT NOT NULL CHECK (period_type IN ('month', 'quarter')),
    period        TEXT NOT NULL,                  -- 2019-05 or FY21-Q1
    period_start  DATE NOT NULL,
    year_role     TEXT NOT NULL CHECK (year_role IN ('current', 'prior_year')),
    segment       TEXT,                           -- PV / CV (V1 moved from PV to CV in July 2016)
    category      TEXT NOT NULL,                  -- SIAM category, e.g. N1, M3-D3, UV2
    models        TEXT NOT NULL DEFAULT '',
    measure       TEXT NOT NULL CHECK (measure IN ('production', 'domestic_sales', 'exports')),
    units         INTEGER NOT NULL CHECK (units >= 0),
    text_quality  TEXT,                           -- clean / ocr_noise
    source_file   TEXT NOT NULL,
    PRIMARY KEY (period_type, period, year_role, category, models, measure)
);

CREATE TABLE tata_market.financials_results (     -- quarterly results: segment table, triangulated
    symbol             TEXT NOT NULL,
    quarter            TEXT NOT NULL,             -- FY26-Q1 = April-June 2025
    section            TEXT NOT NULL CHECK (section IN ('revenue', 'results')),
    segment            TEXT NOT NULL,
    value_crore        NUMERIC NOT NULL,
    readings_agreeing  INTEGER NOT NULL CHECK (readings_agreeing >= 2),
    PRIMARY KEY (symbol, quarter, section, segment)
);

CREATE TABLE tata_market.financials_presentation (   -- investor presentations: 'Group Financials' slide (Tata
                                                     -- Motors until the Oct 2025 split) + TMCV 'P&L Details'
    quarter        TEXT NOT NULL,
    business       TEXT NOT NULL CHECK (business IN ('jlr', 'cv', 'pv', 'others', 'consolidated',
                                                     'cv_standalone', 'cv_consolidated')),   -- the two TMCV bases
    measure        TEXT NOT NULL CHECK (measure IN ('revenue', 'ebitda', 'ebit', 'pbt_bei')),
    value_crore    NUMERIC NOT NULL,               -- as first reported (the quarter's own presentation)
    restated_crore NUMERIC,                        -- a later presentation's different value, if any
    adds_up        BOOLEAN NOT NULL,               -- the slide's arithmetic: businesses add up to consolidated
                                                   -- (Group Financials) / EBITDA + depreciation (+ associates) = EBIT
    source_file    TEXT NOT NULL,
    PRIMARY KEY (quarter, business, measure)
);

CREATE TABLE tata_market.financials_costs (          -- the lines between revenue and EBITDA, same slides, first
                                                     -- deck that printed the quarter; only rows that add up
    quarter            TEXT NOT NULL,
    business           TEXT NOT NULL CHECK (business IN ('jlr', 'cv', 'pv', 'others', 'consolidated',
                                                         'cv_standalone', 'cv_consolidated')),
    revenue_crore      NUMERIC NOT NULL CHECK (revenue_crore > 0),
    grant_crore        NUMERIC,                      -- grant income / incentives (not printed on every slide)
    materials_crore    NUMERIC NOT NULL,             -- costs are negative, as printed
    employee_crore     NUMERIC NOT NULL,
    other_crore        NUMERIC NOT NULL,
    product_dev_crore  NUMERIC,
    fx_crore           NUMERIC,                      -- realised exchange gain / loss
    ebitda_crore       NUMERIC NOT NULL,
    source_file        TEXT NOT NULL,
    PRIMARY KEY (quarter, business),
    CHECK (ABS(revenue_crore + COALESCE(grant_crore, 0) + materials_crore + employee_crore + other_crore
               + COALESCE(product_dev_crore, 0) + COALESCE(fx_crore, 0) - ebitda_crore)
           <= GREATEST(3, 0.005 * revenue_crore))
);

CREATE TABLE tata_market.source_documents (       -- every downloaded file and what could be read from it
    kind         TEXT NOT NULL CHECK (kind IN ('tata_sales_release', 'tata_siam_report', 'competitor_release',
                                               'tata_results', 'tata_presentation')),
    source_file  TEXT NOT NULL,
    symbol       TEXT,
    filed_at     TIMESTAMP,
    period       TEXT,                            -- the month or quarter it reports on
    status       TEXT NOT NULL,                   -- ok / scanned / no table ...
    note         TEXT,
    PRIMARY KEY (kind, source_file)
);

CREATE TABLE tata_market.registrations_monthly (  -- VAHAN: vehicles registered by customers, every maker
    category_group  TEXT NOT NULL,                -- VAHAN Category Group: Four Wheeler, Goods Vehicle, Bus ...
    maker           TEXT NOT NULL,                -- as printed by VAHAN
    company         TEXT NOT NULL,                -- grouped by extract_vahan.COMPANIES (else the maker itself)
    month           DATE NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    units           INTEGER NOT NULL CHECK (units > 0),
    source_file     TEXT NOT NULL,
    PRIMARY KEY (category_group, maker, month)
);

CREATE TABLE tata_market.vahan_files (            -- every VAHAN report the user exported, and what was used
    source_file         TEXT PRIMARY KEY,
    category_group      TEXT,
    financial_year      TEXT,
    scope               TEXT,
    status              TEXT NOT NULL,            -- ok / duplicate / check: rows don't add up / ...
    makers              INTEGER,
    months_kept         INTEGER,
    rows_not_adding_up  INTEGER,
    note                TEXT,
    saved_at            TIMESTAMP,
    sha256              TEXT
);

CREATE TABLE tata_market.load_runs (
    loaded_at    TIMESTAMP NOT NULL,
    table_name   TEXT NOT NULL,
    rows         INTEGER NOT NULL,
    input_file   TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    PRIMARY KEY (loaded_at, table_name, input_file)
);

CREATE TABLE tata_market.refresh_history (        -- one row per monthly refresh (refresh.py), from refresh_log.csv
    run_at              TIMESTAMP PRIMARY KEY,
    finished_at         TIMESTAMP,
    status              TEXT NOT NULL,             -- ok / validation failed / failed at <step>
    new_files           INTEGER,                   -- downloaded from NSE in this run
    new_documents       INTEGER,                   -- documents listed for the first time
    values_added        INTEGER,                   -- monthly sales values that were empty or new
    values_changed      INTEGER,                   -- monthly sales values that differ from before
    registrations_added INTEGER,                   -- VAHAN company-months added
    figures_added       INTEGER,                   -- financial figures (presentations) added
    checks_pass         INTEGER,
    checks_warn         INTEGER,
    checks_fail         INTEGER,
    report_file         TEXT,
    note                TEXT
);

CREATE TABLE tata_market.refresh_changes (        -- what each refresh added or changed, from refresh_changes.csv
    run_at  TIMESTAMP NOT NULL,
    area    TEXT NOT NULL,                         -- sales / registrations / financials / documents
    item    TEXT NOT NULL,                         -- e.g. 'TATA pv_domestic 2026-10'
    change  TEXT NOT NULL CHECK (change IN ('added', 'changed', 'removed', 'now verified')),
    before  TEXT,
    after   TEXT
);
