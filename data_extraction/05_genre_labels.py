"""Attach genre labels and train/val/test splits to every pilot album.

Run after 04_build_incidence.py:

    python data_extraction/05_genre_labels.py

Output (data/processed/album_labels.parquet), one row per studio album
(release group) in the pilot:
  rg_id        MusicBrainz release-group ID
  genre_tags   all genre tags, most-voted first
  label_source 'album' (the album's own tags), 'artist' (album had no genre
               tags, so its main artists' tags are used), or NULL (no tags)
  is_rock      TRUE if any tag is listed in subgenres.csv, FALSE if tagged but
               not rock, NULL if there are no tags at all
  subgenres    every rock subgenre class the album maps to, most-voted first
  subgenre     main class: the class with the most tag votes
  split        'train' / 'val' / 'test' for albums whose subgenre comes from
               their own tags (label_source = 'album'), else NULL. Stratified
               by subgenre and fixed by config.SEED.

Edit subgenres.csv to change the classes. Tags there with a blank subgenre
(for example plain "rock") count as rock but give no class.
"""
import numpy as np

from config import (PARQUET_DIR, PROCESSED_DIR, SEED, SPLIT_FRACTIONS, SUBGENRES_FILE,
                    connect, sql_path)

P, PROC = sql_path(PARQUET_DIR), sql_path(PROCESSED_DIR)
con = connect()

for t in ["tag", "genre", "release_group_tag", "artist_tag", "release_group",
          "artist_credit_name"]:
    con.execute(f"CREATE VIEW {t} AS SELECT * FROM '{P}/{t}.parquet'")

con.execute(f"""
CREATE TABLE subgenre_map AS
SELECT lower(trim(tag)) AS tag, NULLIF(trim(subgenre), '') AS subgenre
FROM read_csv('{sql_path(SUBGENRES_FILE)}', header=true, all_varchar=true)
""")

# Pilot albums: every studio release group that has credits or tracks
con.execute(f"""
CREATE TABLE albums AS
SELECT rg_id FROM '{PROC}/incidence_album.parquet'
UNION
SELECT rg_id FROM '{PROC}/recording_album.parquet'
""")

# Only tags that are official MusicBrainz genres, with a positive vote count
con.execute("""
CREATE TABLE genre_tag AS
SELECT t.id AS tag_id, t.name FROM tag t JOIN genre g ON g.name = t.name
""")

con.execute("""
CREATE TABLE album_tags AS
SELECT r.release_group AS rg_id, g.name, CAST(r.count AS INT) AS votes
FROM release_group_tag r
JOIN genre_tag g ON g.tag_id = r.tag
JOIN albums a ON a.rg_id = r.release_group
WHERE CAST(r.count AS INT) > 0
""")

# Fallback for albums with no genre tags: tags of the album's main artists
con.execute("""
CREATE TABLE artist_fallback AS
SELECT a.rg_id, g.name, SUM(CAST(t.count AS INT)) AS votes
FROM albums a
JOIN release_group rg ON rg.id = a.rg_id
JOIN artist_credit_name acn ON acn.artist_credit = rg.artist_credit
JOIN artist_tag t ON t.artist = acn.artist
JOIN genre_tag g ON g.tag_id = t.tag
WHERE CAST(t.count AS INT) > 0
  AND a.rg_id NOT IN (SELECT rg_id FROM album_tags)
GROUP BY a.rg_id, g.name
""")

con.execute("""
CREATE TABLE tags AS
SELECT rg_id, name, votes, 'album' AS label_source FROM album_tags
UNION ALL
SELECT rg_id, name, votes, 'artist' FROM artist_fallback
""")

con.execute("""
CREATE TABLE class_votes AS
SELECT t.rg_id, m.subgenre, SUM(t.votes) AS votes, COUNT(*) AS n_tags
FROM tags t JOIN subgenre_map m ON m.tag = lower(t.name)
WHERE m.subgenre IS NOT NULL
GROUP BY t.rg_id, m.subgenre
""")

con.execute("""
CREATE TABLE labels AS
WITH per_album AS (
    SELECT t.rg_id,
           list(t.name ORDER BY t.votes DESC, t.name) AS genre_tags,
           any_value(t.label_source) AS label_source,
           bool_or(m.tag IS NOT NULL) AS is_rock
    FROM tags t LEFT JOIN subgenre_map m ON m.tag = lower(t.name)
    GROUP BY t.rg_id
),
classes AS (
    SELECT rg_id,
           list(subgenre ORDER BY votes DESC, n_tags DESC, subgenre) AS subgenres
    FROM class_votes GROUP BY rg_id
)
SELECT a.rg_id, p.genre_tags, p.label_source, p.is_rock, c.subgenres,
       c.subgenres[1] AS subgenre
FROM albums a
LEFT JOIN per_album p USING (rg_id)
LEFT JOIN classes c USING (rg_id)
ORDER BY CAST(a.rg_id AS BIGINT)
""")

# Stratified, seeded splits over albums whose subgenre comes from their own tags.
# Artist-fallback labels are derived from the album's main artists, who are also
# model inputs, so they would leak the answer; they are kept for scope only.
df = con.execute("SELECT * FROM labels").fetchdf()
df["split"] = None
rng = np.random.default_rng(SEED)
labelled = df["subgenre"].notna() & (df["label_source"] == "album")
for cls in sorted(df.loc[labelled, "subgenre"].unique()):
    idx = df.index[labelled & (df["subgenre"] == cls)].to_numpy()
    idx = idx[rng.permutation(len(idx))]
    n_train = round(len(idx) * SPLIT_FRACTIONS["train"])
    n_val = round(len(idx) * SPLIT_FRACTIONS["val"])
    df.loc[idx[:n_train], "split"] = "train"
    df.loc[idx[n_train:n_train + n_val], "split"] = "val"
    df.loc[idx[n_train + n_val:], "split"] = "test"

con.register("labels_df", df)
con.execute(f"""
COPY (SELECT rg_id, CAST(genre_tags AS VARCHAR[]) AS genre_tags, label_source,
             CAST(is_rock AS BOOLEAN) AS is_rock, CAST(subgenres AS VARCHAR[]) AS subgenres,
             subgenre, CAST(split AS VARCHAR) AS split
      FROM labels_df)
TO '{PROC}/album_labels.parquet' (FORMAT PARQUET)
""")

# ---------------------------------------------------------------- report
n = len(df)
print(f"Albums: {n:,}")
print(f"  with album genre tags:  {(df.label_source == 'album').sum():,}")
print(f"  with artist fallback:   {(df.label_source == 'artist').sum():,}")
print(f"  without any genre tag:  {df.label_source.isna().sum():,}")
print(f"  rock:                   {(df.is_rock == True).sum():,}")  # noqa: E712
print(f"  rock with a subgenre:   {df.subgenre.notna().sum():,}")
print(f"  in train/val/test:      {df.split.notna().sum():,} (album-tag labels only)")
print("\nMain subgenre by split")
print(df.dropna(subset=["split"]).pivot_table(
    index="subgenre", columns="split", values="rg_id", aggfunc="count", fill_value=0
)[["train", "val", "test"]].assign(total=lambda x: x.sum(axis=1))
 .sort_values("total", ascending=False).to_string())
