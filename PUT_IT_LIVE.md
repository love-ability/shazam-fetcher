# Shazam fix: how to put it live, and how to undo it
Not deployed. Nothing here runs until you do it.

1. In Supabase, open SQL Editor, paste `1_backup_and_add_history.sql`, press Run. It copies both chart tables and adds the history table.
2. In the shazam-fetcher repository on GitHub, replace `shazam_fetcher.py` with the one here. Railway redeploys by itself if it is linked to that repository.
3. A day later, run `2_check.sql`. Every country should show two captures or more.

To undo: put the old `shazam_fetcher.py` back on GitHub, then run `9_go_back.sql`. The history already collected stays.

What people will notice: the "viral" list was a copy of the top list. It becomes the songs that climbed the most since the day before.
The charts come through shazamio, an unofficial client. Shazam has not given permission for this route.
