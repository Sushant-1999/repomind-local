# Shared by setup.sh and rmind. An explicit override must work as supplied.
repomind_python() {
    if [ -n "${PYTHON:-}" ]; then
        set -- "$PYTHON"
    else
        set -- python3 python3.15 python3.14 python3.13 python3.12
    fi
    for candidate do
        if command -v "$candidate" >/dev/null 2>&1 &&
            "$candidate" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 12))' >/dev/null 2>&1; then
            export PYTHON="$candidate"
            return 0
        fi
    done
    echo 'RepoMind: Python 3.12+ required. Set PYTHON to a working interpreter path.' >&2
    return 2
}
repomind_python
