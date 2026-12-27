-- STEP 3. Run a day after the new collector goes live. Good: at least two captures for each country, and top_rows near 200.
SELECT h.country_code, count(DISTINCT h.captured_at) AS captures, max(h.captured_at) AS newest,
       (SELECT count(*) FROM shazam_charts c WHERE c.country_code = h.country_code) AS top_rows
FROM shazam_chart_history h WHERE h.chart = 'top' GROUP BY 1 ORDER BY 2, 1;
