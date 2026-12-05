"use client";

// Post tracker (docs/SPEC.md "Browser routes"): where each clip went and its
// views, entered by hand. /posts?clip=<id>&generation=<id> opens the form to
// log a post for that clip (the gallery's "Log post" link).

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { ApiError, createPost, getClips, listAllPosts, patchPost, type ClipItem, type Post } from "@/lib/api";
import { formatTime } from "@/lib/timestamps";

const PLATFORMS = ["TikTok", "YouTube Shorts", "Instagram Reels", "X", "Facebook Reels"];

export default function PostsPage() {
  return (
    <Suspense fallback={<p className="empty">Loading…</p>}>
      <PostTracker />
    </Suspense>
  );
}

function PostTracker() {
  const search = useSearchParams();
  const clipId = search.get("clip");
  const generationId = search.get("generation");

  const [posts, setPosts] = useState<Post[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setPosts(await listAllPosts());
      setListError(null);
    } catch (e) {
      setListError(e instanceof ApiError ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  const replace = (p: Post) => setPosts((all) => (all ?? []).map((x) => (x.id === p.id ? p : x)));
  const totalViews = (posts ?? []).reduce((n, p) => n + (p.views ?? 0), 0);

  return (
    <>
      <h1>Posts</h1>
      {clipId && <LogPostForm clipId={clipId} generationId={generationId} onLogged={reload} />}

      <h2>Where your clips went</h2>
      {listError && <p className="notice">Could not load posts: {listError}</p>}
      {posts === null && !listError && <p className="empty">Loading…</p>}
      {posts && posts.length === 0 && (
        <p className="empty">No posts yet. Use “Log post” on a ready clip in its gallery after you post it.</p>
      )}
      {posts && posts.length > 0 && (
        <>
          <p className="hint" data-testid="post-summary">
            {posts.length} post{posts.length === 1 ? "" : "s"} · {totalViews.toLocaleString()} views
          </p>
          <ul className="posts">
            {posts.map((p) => (
              <PostRow key={p.id} post={p} onSaved={replace} />
            ))}
          </ul>
        </>
      )}
    </>
  );
}

function clipTitle(c: Post["clip"] | ClipItem | null, fallbackId: string): string {
  if (!c) return fallbackId;
  const rank = c.rank != null ? `#${c.rank}` : "Clip";
  const times = c.start_ms != null && c.end_ms != null ? ` · ${formatTime(c.start_ms)}–${formatTime(c.end_ms)}` : "";
  return `${rank}${times}`;
}

function nowLocalInput(): string {
  const d = new Date();
  d.setSeconds(0, 0);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function LogPostForm({ clipId, generationId, onLogged }: { clipId: string; generationId: string | null; onLogged: () => void }) {
  const [clip, setClip] = useState<ClipItem | null>(null);
  const [platform, setPlatform] = useState("");
  const [url, setUrl] = useState("");
  const [postedAt, setPostedAt] = useState(nowLocalInput);
  const [views, setViews] = useState("");
  const [notes, setNotes] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);

  useEffect(() => {
    if (!generationId) return;
    getClips(generationId)
      .then((r) => setClip(r.clips.find((c) => c.id === clipId) ?? null))
      .catch(() => setClip(null));
  }, [clipId, generationId]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const problems: string[] = [];
    if (!platform.trim()) problems.push("Say where you posted it");
    if (!url.trim()) problems.push("Paste the post's link");
    const when = new Date(postedAt).getTime();
    if (!postedAt || !Number.isFinite(when)) problems.push("Pick when you posted it");
    const v = views.trim() === "" ? null : Number(views);
    if (v !== null && (!Number.isInteger(v) || v < 0)) problems.push("Views must be a whole number");
    setErrors(problems);
    if (problems.length) return;
    setBusy(true);
    try {
      const p = await createPost(clipId, { platform: platform.trim(), url: url.trim(), posted_at: when, views: v, notes });
      setDone(`Logged on ${p.platform}.`);
      setUrl("");
      setViews("");
      setNotes("");
      onLogged();
    } catch (err) {
      setErrors([err instanceof ApiError ? err.message : String(err)]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" aria-label="Log a post">
      <h2 className="panel-title">Log a post</h2>
      <p className="hint" data-testid="log-clip">
        For clip {clipTitle(clip, clipId)}
        {clip?.hook_text ? ` · “${clip.hook_text}”` : ""}
        {generationId && (
          <>
            {" · "}
            <Link href={`/generations/${encodeURIComponent(generationId)}`}>back to the gallery</Link>
          </>
        )}
      </p>
      <form onSubmit={submit} noValidate className="post-form">
        <div className="field">
          <label htmlFor="platform">Platform</label>
          <input id="platform" type="text" list="platforms" maxLength={40} value={platform} onChange={(e) => setPlatform(e.target.value)} />
          <datalist id="platforms">
            {PLATFORMS.map((p) => (
              <option key={p} value={p} />
            ))}
          </datalist>
        </div>
        <div className="field wide">
          <label htmlFor="post-url">Link to the post</label>
          <input id="post-url" type="url" inputMode="url" autoComplete="off" placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="posted-at">Posted</label>
          <input id="posted-at" type="datetime-local" value={postedAt} onChange={(e) => setPostedAt(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="views">
            Views <span className="hint">optional</span>
          </label>
          <input id="views" type="number" inputMode="numeric" min={0} step={1} value={views} onChange={(e) => setViews(e.target.value)} />
        </div>
        <div className="field wide">
          <label htmlFor="post-notes">
            Notes <span className="hint">optional</span>
          </label>
          <input id="post-notes" type="text" maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </div>
        {errors.length > 0 && (
          <ul className="errors wide" role="alert" data-testid="form-errors">
            {errors.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        )}
        <div className="actions wide">
          <button type="submit" className="btn" disabled={busy}>
            {busy ? "Saving…" : "Log post"}
          </button>
          {done && (
            <span className="saved-inline" role="status">
              {done}
            </span>
          )}
        </div>
      </form>
    </section>
  );
}

function PostRow({ post, onSaved }: { post: Post; onSaved: (p: Post) => void }) {
  const [views, setViews] = useState(post.views == null ? "" : String(post.views));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const c = post.clip;

  useEffect(() => setViews(post.views == null ? "" : String(post.views)), [post.views]);

  async function update(e: React.FormEvent) {
    e.preventDefault();
    const v = views.trim() === "" ? null : Number(views);
    if (v !== null && (!Number.isInteger(v) || v < 0)) {
      setError("Views must be a whole number");
      return;
    }
    setBusy(true);
    try {
      onSaved(await patchPost(post.id, { views: v }));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="post" data-testid="post-row">
      <div className="post-main">
        <div className="post-clip">
          {c ? (
            <Link href={`/generations/${encodeURIComponent(c.generation_id)}`}>{clipTitle(c, post.clip_id)}</Link>
          ) : (
            post.clip_id
          )}
          {c?.hook_text && <span className="post-hook">{c.hook_text}</span>}
        </div>
        <div className="post-where">
          <span className="badge">{post.platform}</span>
          <a href={post.url} target="_blank" rel="noopener noreferrer" className="post-url">
            {post.url}
          </a>
        </div>
        <div className="hint">
          Posted {new Date(post.posted_at).toLocaleString()}
          {post.notes ? ` · ${post.notes}` : ""}
        </div>
      </div>
      <form className="post-views" onSubmit={update} noValidate>
        <label htmlFor={`views-${post.id}`} className="sr-only">
          Views for this post
        </label>
        <input
          id={`views-${post.id}`}
          type="number"
          inputMode="numeric"
          min={0}
          step={1}
          value={views}
          placeholder="Views"
          onChange={(e) => setViews(e.target.value)}
          data-testid="views-input"
        />
        <button type="submit" className="btn secondary" disabled={busy}>
          Update
        </button>
        <span className="hint checked" data-testid="views-checked">
          {post.views == null ? "Views not checked" : `${post.views.toLocaleString()} views · checked ${new Date(post.views_checked_at!).toLocaleDateString()}`}
        </span>
        {error && (
          <span className="error-inline" role="alert">
            {error}
          </span>
        )}
      </form>
    </li>
  );
}
