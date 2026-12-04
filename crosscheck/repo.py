"""Repo finder: nearest ancestor with a .git, and the branch a repo is on."""
import os


def default_root():
    """The repo this package lives in: the parent of the crosscheck/ folder, symlinks resolved (IAC-720)."""
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def extra_roots(values):
    """Real paths of extra allowed repo roots. Each must be an absolute, existing directory, else ValueError.

    The filesystem root is refused: it would allow every path.
    """
    out = []
    for value in values:
        if not isinstance(value, str) or not value.strip() or not os.path.isabs(value):
            raise ValueError("--also-root %r must be an absolute path" % (value,))
        if not os.path.isdir(value):
            raise ValueError("--also-root %s is not an existing directory" % value)
        real = os.path.realpath(value)
        if real == os.path.dirname(real):
            raise ValueError("--also-root %s is the filesystem root, which would allow every path" % value)
        out.append(real)
    return out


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
