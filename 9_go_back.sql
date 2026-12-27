-- ONLY IF SOMETHING IS WRONG. First put the old shazam_fetcher.py back, then run this.
-- Restores both chart tables to the copies made in step 1. The collected history is kept.
BEGIN;
DELETE FROM shazam_charts;
INSERT INTO shazam_charts (track_title, artist_name, shazam_track_id, country_code, chart_position, captured_at)
  SELECT track_title, artist_name, shazam_track_id, country_code, chart_position, captured_at FROM shazam_charts_before;
DELETE FROM shazam_viral_charts;
INSERT INTO shazam_viral_charts (track_title, artist_name, shazam_track_id, country_code, chart_position, captured_at)
  SELECT track_title, artist_name, shazam_track_id, country_code, chart_position, captured_at FROM shazam_viral_charts_before;
COMMIT;
