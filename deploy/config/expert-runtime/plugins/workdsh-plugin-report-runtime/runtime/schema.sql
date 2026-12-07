create table if not exists commits(
  id text primary key,
  parent_id text,
  tree_hash text not null,
  author text not null,
  at text not null,
  kind text not null,
  message text
);
create table if not exists blobs(
  hash text primary key,
  kind text not null,
  content text not null,
  bytes integer
);
create table if not exists tree_entries(
  commit_id text not null,
  path text not null,
  blob_hash text not null,
  primary key(commit_id, path)
);
create table if not exists refs(
  name text primary key,
  commit_id text not null,
  updated_at text not null
);
create table if not exists events(
  id integer primary key autoincrement,
  commit_id text not null,
  entity_type text not null,
  entity_id text not null,
  event text not null,
  old_hash text,
  new_hash text,
  section text,
  at text not null,
  note text
);
create table if not exists gate_results(
  id integer primary key autoincrement,
  commit_id text not null,
  gate_id text not null,
  level text not null,
  status text not null,
  payload_json text,
  at text not null
);
