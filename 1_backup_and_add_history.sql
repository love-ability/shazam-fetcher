-- STEP 1. Run in the Supabase SQL Editor before the new collector goes live. Changes nothing the app reads today.
CREATE TABLE IF NOT EXISTS shazam_charts_before AS TABLE shazam_charts;
CREATE TABLE IF NOT EXISTS shazam_viral_charts_before AS TABLE shazam_viral_charts;
ALTER TABLE shazam_charts_before ENABLE ROW LEVEL SECURITY;
ALTER TABLE shazam_viral_charts_before ENABLE ROW LEVEL SECURITY;



CREATE TABLE IF NOT EXISTS shazam_chart_history (
  id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  chart           TEXT NOT NULL,
  country_code    TEXT NOT NULL,
  chart_position  INTEGER NOT NULL,
  track_title     TEXT NOT NULL,
  artist_name     TEXT NOT NULL,
  shazam_track_id TEXT,
  captured_at     TIMESTAMPTZ NOT NULL,
  UNIQUE (chart, country_code, captured_at, chart_position)
);
CREATE INDEX IF NOT EXISTS idx_shazam_history_track ON shazam_chart_history (shazam_track_id, captured_at);

-- Private: row level security on, and no public read rule.
ALTER TABLE shazam_chart_history ENABLE ROW LEVEL SECURITY;

-- Add only: an update or delete is refused, even for the collector's own key.
CREATE OR REPLACE FUNCTION shazam_history_add_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'shazam_chart_history is add only'; END $$;
DROP TRIGGER IF EXISTS shazam_history_add_only ON shazam_chart_history;
CREATE TRIGGER shazam_history_add_only BEFORE UPDATE OR DELETE ON shazam_chart_history
  FOR EACH ROW EXECUTE FUNCTION shazam_history_add_only();

-- Keep what is in the tables today as the first capture.
INSERT INTO shazam_chart_history (chart, country_code, chart_position, track_title, artist_name, shazam_track_id, captured_at)
SELECT 'top', country_code, chart_position, track_title, artist_name, shazam_track_id, max(captured_at) OVER (PARTITION BY country_code)
FROM shazam_charts WHERE captured_at IS NOT NULL ON CONFLICT DO NOTHING;
