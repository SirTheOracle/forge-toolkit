import { useCallback, useEffect, useState } from "react";
import { ApiProblem, listDirectory } from "../api";
import type { DirectoryListing } from "../types";
import { basename } from "../projects";

interface Props {
  /** Where to start; the server's home folder when absent. */
  initialPath?: string | null;
  /** "Use this folder": the chosen directory and a default project name (its basename). */
  onChoose: (directory: string, defaultName: string) => void;
  disabled?: boolean;
  /** Editing this project: its own repository is not "already in a project". */
  allowProject?: string | null;
}

export const NOT_GIT_TEXT = "This folder is not a Git repository. Create one first (`git init`, then make a first commit), then add it as a project.";

/** Folder browser for choosing a project directory (plan §3.7, C8). Every folder can be
 * reached by clicks alone; "Go to folder" is a secondary typed shortcut to the same listing. */
export default function DirectoryPicker({ initialPath, onChoose, disabled, allowProject }: Props) {
  const [listing, setListing] = useState<DirectoryListing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hidden, setHidden] = useState(false);
  const [typed, setTyped] = useState("");
  const [loading, setLoading] = useState(false);

  // A failed listing (403/404/422) keeps the previous folder on screen.
  const open = useCallback(async (path: string | null | undefined, showHidden: boolean) => {
    setLoading(true);
    try {
      const next = await listDirectory(path ?? null, showHidden);
      setListing(next);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiProblem ? e.problem.detail : "Folder listing unavailable.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void open(initialPath, false); }, [initialPath, open]);

  const here = listing?.path ?? "";
  const covered = listing?.project && listing.project.id !== allowProject ? listing.project : null;
  const usable = Boolean(listing && listing.in_git && !covered);
  return (
    <div className="picker" aria-label="Folder browser" role="group">
      <div className="picker-head">
        <button type="button" disabled={!listing?.parent || loading} onClick={() => { void open(listing?.parent, hidden); }}>Up</button>
        <code className="picker-path" title={here}>{here || "…"}</code>
      </div>
      {listing && listing.shortcuts.length > 0 && (
        <div className="picker-shortcuts">
          {listing.shortcuts.map((s) => (
            <button type="button" key={s.directory} title={s.directory} onClick={() => { void open(s.directory, hidden); }}>{s.name}</button>
          ))}
        </div>
      )}
      {error && <p role="alert" className="picker-error">{error}</p>}
      <ul className="picker-list" aria-label="Subfolders">
        {listing?.entries.map((entry) => (
          <li key={entry.path}>
            <button type="button" onClick={() => { void open(entry.path, hidden); }}>
              {entry.name}
              {entry.is_git && <span className="tag">Git</span>}
              {entry.is_symlink && <span className="tag">link</span>}
            </button>
          </li>
        ))}
        {listing && listing.entries.length === 0 && <li className="picker-empty">No subfolders.</li>}
      </ul>
      {listing?.truncated && <p className="picker-note">Showing the first 500 folders.</p>}
      <label className="picker-hidden">
        <input type="checkbox" checked={hidden} onChange={(e) => { setHidden(e.target.checked); void open(here || null, e.target.checked); }} />
        Show hidden folders
      </label>
      <form className="picker-goto" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) void open(typed.trim(), hidden); }}>
        <input aria-label="Go to folder" placeholder="/absolute/path" value={typed} onChange={(e) => setTyped(e.target.value)} />
        <button type="submit">Go</button>
      </form>
      {listing && !listing.in_git && <p className="picker-note">{NOT_GIT_TEXT}</p>}
      {covered && <p className="picker-note">Already in project {covered.name}.</p>}
      <button type="button" className="picker-use" disabled={!usable || disabled}
        onClick={() => { if (listing) onChoose(listing.path, basename(listing.path)); }}>Use this folder</button>
    </div>
  );
}
