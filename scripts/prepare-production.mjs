import pg from "pg";

if (process.env.VERCEL_ENV === "production") {
  const connectionString = process.env.DATABASE_URL;
  if (!connectionString) throw new Error("Production DATABASE_URL is required");
  const client = new pg.Client({ connectionString, connectionTimeoutMillis: 12000 });
  try {
    await client.connect();
    await client.query("BEGIN");
    await client.query(`
      SET LOCAL lock_timeout = '5s';
      SET LOCAL statement_timeout = '15s';
      SELECT pg_advisory_xact_lock(79501422);
      SELECT id,start_latitude,start_longitude,distance,num_sites,game_type FROM hunt LIMIT 0;
      ALTER TABLE location ADD COLUMN IF NOT EXISTS story_source json;
      SELECT id,hunt_id,name,latitude,longitude,description,clues,story_source FROM location LIMIT 0;
      CREATE TABLE IF NOT EXISTS progress (
        id serial PRIMARY KEY, hunt_id integer UNIQUE NOT NULL REFERENCES hunt(id) ON DELETE CASCADE,
        current_stop_index integer NOT NULL, unlocked_clue_level integer NOT NULL,
        score integer NOT NULL, completed_stop_ids json NOT NULL,
        is_complete boolean NOT NULL, updated_at timestamptz NOT NULL
      );
      CREATE TABLE IF NOT EXISTS source_cache (
        key varchar(512) PRIMARY KEY, data json NOT NULL, expires bigint NOT NULL
      );
      CREATE INDEX IF NOT EXISTS ix_source_cache_expires ON source_cache(expires);
      CREATE TABLE IF NOT EXISTS provider_window (
        provider varchar(256) PRIMARY KEY, resume_at timestamptz NOT NULL
      );
      SELECT id,hunt_id,current_stop_index,unlocked_clue_level,score,completed_stop_ids,
             is_complete,updated_at FROM progress LIMIT 0;
      SELECT key,data,expires FROM source_cache LIMIT 0;
      SELECT provider,resume_at FROM provider_window LIMIT 0;
      ALTER TABLE hunt ADD COLUMN IF NOT EXISTS owner_digest varchar(64);
      SELECT owner_digest FROM hunt LIMIT 0;
    `);
    await client.query("COMMIT");
    console.log("Production hunt schema verified");
  } catch (error) {
    console.error("Production schema check failed", error.code || error.name);
    process.exitCode = 1;
  } finally {
    // Disconnect rolls back any open transaction.
    await client.end();
  }
}
