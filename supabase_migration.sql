-- Run this in your Supabase SQL Editor to create the Shazam chart tables
-- Go to: supabase.com → your project → SQL Editor → New Query → paste and run

CREATE TABLE IF NOT EXISTS shazam_charts (
  id              UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  track_title     TEXT NOT NULL,
  artist_name     TEXT NOT NULL,
  shazam_track_id TEXT,
  country_code    TEXT NOT NULL,  -- 'global' or ISO country code e.g. 'US', 'GB'
  chart_position  INTEGER NOT NULL,
  captured_at     TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_shazam_charts_country ON shazam_charts (country_code);
CREATE INDEX IF NOT EXISTS idx_shazam_charts_position ON shazam_charts (chart_position);
CREATE INDEX IF NOT EXISTS idx_shazam_charts_captured ON shazam_charts (captured_at DESC);

CREATE TABLE IF NOT EXISTS shazam_viral_charts (
  id              UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  track_title     TEXT NOT NULL,
  artist_name     TEXT NOT NULL,
  shazam_track_id TEXT,
  country_code    TEXT NOT NULL,
  chart_position  INTEGER NOT NULL,
  captured_at     TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_shazam_viral_country ON shazam_viral_charts (country_code);
CREATE INDEX IF NOT EXISTS idx_shazam_viral_position ON shazam_viral_charts (chart_position);
CREATE INDEX IF NOT EXISTS idx_shazam_viral_captured ON shazam_viral_charts (captured_at DESC);

-- Enable Row Level Security (RLS) — required for publishable key access
ALTER TABLE shazam_charts ENABLE ROW LEVEL SECURITY;
ALTER TABLE shazam_viral_charts ENABLE ROW LEVEL SECURITY;

-- Allow read access with publishable key
CREATE POLICY "Allow public read" ON shazam_charts FOR SELECT USING (true);
CREATE POLICY "Allow public read" ON shazam_viral_charts FOR SELECT USING (true);

-- Allow write only with secret key (service role bypasses RLS)
-- The Python fetcher uses the secret key so it can write freely.
