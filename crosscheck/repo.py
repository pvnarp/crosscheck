"""Repo finder: nearest ancestor with a .git, and the branch a repo is on."""
import os


def find_repo(path, root):
    """Return the nearest ancestor of path that holds a .git, else root."""
    if not path or not isinstance(path, str):
        return root
    cur = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return root
        cur = parent


def _git_dir(repo_dir):
    dot_git = os.path.join(repo_dir, ".git")
    if os.path.isdir(dot_git):
        return dot_git
    if os.path.isfile(dot_git):
        with open(dot_git, "r", encoding="utf-8") as fh:
            first = fh.readline().strip()
        if first.startswith("gitdir:"):
            target = first[len("gitdir:"):].strip()
            return os.path.normpath(os.path.join(repo_dir, target))
    return None


def read_branch(repo_dir):
    """Return the branch named by <repo>/.git/HEAD, or None if unreadable or detached."""
    try:
        git_dir = _git_dir(repo_dir)
        if git_dir is None:
            return None
        with open(os.path.join(git_dir, "HEAD"), "r", encoding="utf-8") as fh:
            head = fh.read().strip()
    except (OSError, UnicodeDecodeError):
        return None
    prefix = "ref: refs/heads/"
    if head.startswith(prefix) and len(head) > len(prefix):
        return head[len(prefix):]
    return None
