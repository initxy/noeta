"""The programs a shell command may run and still only read: each one's
flags and operands (:class:`Spec`), the read-only ``git`` and ``docker``
subcommands, the programs ``xargs`` may run, ``find``'s harmless primaries,
and how a program's words parse against its spec (:func:`parse_flags`)."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from noeta.toolkit.shell_syntax import Word


@dataclass(frozen=True)
class Spec:
    """What one read-only program accepts. ``flags``: flags taking no value
    (a long one written ``--x=`` also takes an attached ``=value``);
    ``valued``: flags taking a value (the next word, or attached);
    ``path_valued``: of those, the ones whose value is a path;
    ``attached``: flags whose value, if any, is in the same word (``-U5``):
    taking the next word for it would hide a flag there. Operands are
    ``paths``, ``text`` or ``pattern`` (text first, then paths, unless a
    ``pattern_flags`` flag gave the pattern). ``numeric``: ``-5`` is a
    count. ``any_flags``: every word is plain text (``echo``).
    ``lead_glob``: no flag of the program writes, runs or reaches outside
    the directory, so an operand may start with a glob (``ls *.py``) though
    it may expand to a name that reads as a flag. ``glob_valued``: flags
    whose value is a file pattern and may be an unquoted glob."""

    flags: frozenset[str] = frozenset()
    valued: frozenset[str] = frozenset()
    path_valued: frozenset[str] = frozenset()
    attached: frozenset[str] = frozenset()
    operands: str = "paths"
    pattern_flags: frozenset[str] = frozenset()
    numeric: bool = False
    any_flags: bool = False
    lead_glob: bool = False
    glob_valued: frozenset[str] = frozenset()
    max_operands: int | None = None
    #: A flag after an operand is refused: some builds take it for a file, and
    #: then another operand has another meaning.
    flags_first: bool = False
    #: A last look at the parsed flags and operands.
    check: Callable[[list[tuple[str, str | None]], list[Word]], bool] | None = None


def _set(text: str) -> frozenset[str]:
    return frozenset(text.split())


def _spec(flags: str = "", valued: str = "", path_valued: str = "", glob_valued: str = "",
          attached: str = "", **kw: object) -> Spec:
    return Spec(flags=_set(flags), valued=_set(valued) | _set(path_valued) | _set(glob_valued),
                 path_valued=_set(path_valued), glob_valued=_set(glob_valued),
                 attached=_set(attached), **kw)  # type: ignore[arg-type]


_GREP = _spec(
    "-i -v -n -c -l -L -h -H -r -E -F -G -P -w -x -o -s -q -z -a -I -b -U -T -Z "
    "--color --color= --colour= --recursive --ignore-case "
    "--no-ignore-case --invert-match --line-number --count --files-with-matches "
    "--files-without-match --no-filename --with-filename --word-regexp --line-regexp "
    "--only-matching --no-messages --quiet --silent --null --null-data --text "
    "--extended-regexp --fixed-strings --basic-regexp --perl-regexp --byte-offset "
    "--initial-tab --binary-files= --label=",
    valued="-e -m -A -B -C --regexp --max-count --after-context --before-context --context",
    glob_valued="--include --exclude --exclude-dir",
    path_valued="-f --file", operands="pattern", pattern_flags=_set("-e --regexp -f --file"),
    numeric=True, lead_glob=True)
_RG = _spec(
    "-i -s -S -v -n -N -c -l -w -x -o -F -P -U -H -I -u -uu -uuu -a -z -0 -p -q -e "
    "--ignore-case --case-sensitive --smart-case --invert-match --line-number "
    "--no-line-number --count --count-matches --files-with-matches --files-without-match "
    "--word-regexp --line-regexp --only-matching --fixed-strings --pcre2 --multiline "
    "--with-filename --no-filename --no-heading --heading --hidden --no-ignore "
    "--no-ignore-vcs --text --null --pretty --quiet --files --json --vimgrep "
    "--column --stats --sort= --sortr= --color= --type-list --trim --unrestricted "
    "--no-messages --max-columns-preview --passthru --crlf --byte-offset --version",
    valued="-e -t -T -m -A -B -C -d -M -r -j --regexp --type --type-not "
           "--max-count --after-context --before-context --context --max-depth --max-columns "
           "--replace --threads --max-filesize --encoding -E",
    path_valued="-f --file --ignore-file", glob_valued="-g --glob --iglob", operands="pattern",
    pattern_flags=_set("-e --regexp -f --file --files --type-list"))


def _jq_ok(_flags: list[tuple[str, str | None]], operands: list[Word]) -> bool:
    if not operands:
        return True
    return not re.search(r"\$ENV\b|\benv\b|\binput_filename\b|\bimport\b|\binclude\b"
                         r"|\$__loc__|\bdebug\b|\bstderr\b|\binput\b|\binputs\b",
                         operands[0].text)


def _ls_ok(flags: list[tuple[str, str | None]], _operands: list[Word]) -> bool:
    names = {name for name, _v in flags}
    return not (names & {"-L", "--dereference"} and names & {"-R", "--recursive"})


def _date_ok(_flags: list[tuple[str, str | None]], operands: list[Word]) -> bool:
    return all(w.text.startswith("+") for w in operands)


def _sed_part(end: str, *, brackets: bool) -> str:
    """Text up to an unescaped ``end``. With ``brackets``, only a bracket
    expression every ``sed`` ends at the same ``]`` passes: not one holding
    ``end`` or ``[``, starting with ``]`` or with a backslash before its end.
    A character is matched in one way only, so a long script costs no more
    than its length. No possessive quantifiers: early Python 3.11 releases
    match them wrongly."""
    if not brackets:
        return rf"(?:[^{end}\\\n]|\\.)*"
    inside = rf"\[:[a-z]+:\]|[^\]\[{end}\\\n]|\\[^\]\[{end}\n]"
    return rf"(?:[^{end}\\\n\[]|\\.|\[(?!\^?\])(?:{inside})+\])*"


_SED_ADDRESS = rf"(?:\d+|\$|/{_sed_part('/', brackets=True)}/[IM]*)"
_SED_SUBSTITUTE = "|".join(
    rf"s[{d}]{_sed_part(d, brackets=True)}[{d}]{_sed_part(d, brackets=False)}[{d}][gpiImM\d]*"
    for d in "/|#,@:%")
#: A ``sed`` script made of commands that only pick, drop, number or rewrite
#: the lines it prints: no ``w``, ``r``, ``e`` (nor those flags of ``s``).
_SED_SCRIPT = re.compile(
    r"(?:[\s;}]*"
    rf"(?:{_SED_ADDRESS}(?:~\d+)?(?:\s*,\s*(?:{_SED_ADDRESS}|[+~]\d+))?\s*)?(?:!\s*)?"
    rf"(?:\{{|(?:[pdDPnNgGhHxlq=]|{_SED_SUBSTITUTE})[ \t]*(?=[;}}\n]|\Z)))+[\s;}}]*")

#: In a legacy double-byte locale (GBK, Shift JIS) ``sed`` can take the second
#: of these for a half of the character before it.
_SED_SWALLOWED = re.compile(r"[^\x00-\x7f][\\\[\]|@]")


def _sed_ok(flags: list[tuple[str, str | None]], operands: list[Word]) -> bool:
    scripts = [value or "" for name, value in flags if name in ("-e", "--expression")]
    if not scripts:
        if not operands or not operands[0].plain:
            return False
        scripts = [operands[0].text]
    return all(_SED_SCRIPT.fullmatch(script) and not _SED_SWALLOWED.search(script)
               for script in scripts)


def _ip_ok(_flags: list[tuple[str, str | None]], operands: list[Word]) -> bool:
    return [w.text for w in operands] == ["addr"]


def _lsof_ok(flags: list[tuple[str, str | None]], operands: list[Word]) -> bool:
    # ``+m`` writes a file and ``+r`` never ends; a value that reads as a flag is taken as one.
    return not any((value or "").startswith(("-", "+")) for _name, value in flags) and not any(
        w.text.startswith("+") for w in operands)


def _man_ok(_flags: list[tuple[str, str | None]], operands: list[Word]) -> bool:
    # A page's name, never a file's.
    return all(re.fullmatch(r"\w[\w.+:()-]*", w.text) for w in operands)


_FD = _spec(
    "-H -I -a -g -F -s -i -p -0 -1 -q --hidden --no-ignore --no-ignore-vcs --no-ignore-parent "
    "--absolute-path --glob --regex --fixed-strings --case-sensitive --ignore-case --full-path "
    "--print0 --quiet --prune --one-file-system --show-errors --version",
    valued="-e -t -d -E -S -o -c -j --extension --type --max-depth --min-depth --exact-depth "
           "--exclude --size --changed-within --changed-before --owner --color --threads "
           "--max-results",
    path_valued="--base-directory --search-path", operands="pattern")


#: Programs that only read (or print), with the flags each accepts. A
#: program missing here, or a flag missing from its list, is not read-only.
#: Left out on purpose: ``env``, ``command``, ``nice``, ``xargs`` (they run
#: another program; ``xargs`` and ``timeout`` are judged with theirs), ``less`` /
#: ``more`` (run commands), ``yq`` (``-i``), ``printenv`` (prints secrets),
#: ``awk`` (runs programs, writes files), and the flags that make a
#: recursion follow every link it meets (``grep -R``, ``rg -L``, ``find -L``,
#: ``du -L``, ``tree -l``, ``ls -LR``, ``fd -L``): only the paths written on
#: the command line are checked for where they lead.
READ_ONLY: dict[str, Spec] = {
    "cat": _spec("-A -b -e -E -n -s -t -T -u -v --show-all --number --number-nonblank "
                 "--squeeze-blank --show-ends --show-tabs --show-nonprinting", lead_glob=True),
    "head": _spec("-q -v -z --quiet --silent --verbose --zero-terminated",
                  valued="-n -c --lines --bytes", numeric=True, lead_glob=True),
    "tail": _spec("-q -v -z -r -f -F --quiet --silent --verbose --zero-terminated --retry "
                  "--follow --follow=", valued="-n -c -s --lines --bytes --pid --sleep-interval",
                  numeric=True, lead_glob=True),
    "wc": _spec("-c -m -l -L -w --bytes --chars --lines --words --max-line-length",
                lead_glob=True),
    "ls": _spec(" ".join(f"-{c}" for c in "aAbBcCdfFgGhHiklLmnNopqQrRsStuUvxX1Z") +
                " --all --almost-all --human-readable --si --classify --color --color= "
                "--group-directories-first --full-time --time-style= --sort= --time= "
                "--reverse --recursive --size --inode --directory --dereference --no-group "
                "--numeric-uid-gid --indicator-style= --format= --quoting-style= "
                "--literal --escape --hide= --ignore= --ignore-backups --width=",
                valued="-I -w -T --ignore --hide --block-size", lead_glob=True,
                check=_ls_ok),
    "pwd": _spec("-L -P", operands="none"),
    "echo": _spec(any_flags=True, operands="text"),
    "printf": _spec(any_flags=True, operands="text"),
    "true": _spec(any_flags=True, operands="text"),
    "false": _spec(any_flags=True, operands="text"),
    "test": _spec(any_flags=True, operands="text"),
    "[": _spec(any_flags=True, operands="text"),
    "which": _spec("-a -s", operands="text"),
    "type": _spec("-a -t -p -P -f", operands="text"),
    "file": _spec("-b -i -L -h -z -k -N -0 -r --brief --mime --mime-type --mime-encoding "
                  "--dereference --no-dereference --uncompress --keep-going --raw"),
    "stat": _spec("-L -t -f --dereference --terse --file-system",
                  valued="-c --format --printf", lead_glob=True),
    "du": _spec("-a -b -c -h -k -m -s -x -H -l -0 --all --bytes --total --human-readable "
                "--summarize --apparent-size --one-file-system --dereference-args --si "
                "--max-depth= --threshold= --time",
                valued="-d -t -B --max-depth --exclude --block-size", lead_glob=True),
    "df": _spec("-a -h -H -i -k -l -P -T --all --human-readable --si --inodes --local "
                "--portability --print-type --total --output="),
    "tree": _spec("-a -d -f -i -s -h -D -C -n -F -p -u -g -q -N -r -t -v -U -x -J -X "
                  "--noreport --dirsfirst --du --prune --gitignore --charset= --sort=",
                  valued="-L -I -P --filelimit"),
    "grep": _GREP, "egrep": _GREP, "fgrep": _GREP,
    "rg": _RG,
    # Not ``-i`` (writes) nor ``-f`` (a script the text does not show).
    "sed": _spec("-n -E -r -s -u -z --quiet --silent --regexp-extended --separate --unbuffered "
                 "--null-data --posix --sandbox", valued="-e --expression", operands="pattern",
                 pattern_flags=_set("-e --expression"), flags_first=True, check=_sed_ok),
    "sort": _spec("-b -d -f -g -i -M -h -n -R -r -V -c -C -m -s -u -z --ignore-leading-blanks "
                  "--dictionary-order --ignore-case --general-numeric-sort --human-numeric-sort "
                  "--month-sort --numeric-sort --random-sort --reverse --version-sort --check "
                  "--merge --stable --unique --zero-terminated",
                  valued="-k -t -S --key --field-separator --buffer-size --parallel"),
    "uniq": _spec("-c -d -D -u -i -z --count --repeated --unique --ignore-case "
                  "--zero-terminated --all-repeated= --group=",
                  valued="-f -s -w --skip-fields --skip-chars --check-chars", max_operands=1),
    "cut": _spec("-s -z -n --complement --only-delimited --zero-terminated",
                 valued="-b -c -f -d --bytes --characters --fields --delimiter "
                        "--output-delimiter"),
    "tr": _spec("-c -C -d -s -t --complement --delete --squeeze-repeats --truncate-set1",
                operands="text"),
    "nl": _spec("-p", valued="-b -n -w -s -v -i"),
    "paste": _spec("-s -z --serial --zero-terminated", valued="-d --delimiters"),
    "tac": _spec("-b -r --before --regex", valued="-s --separator", lead_glob=True),
    "rev": _spec("-0 --zero", lead_glob=True),
    "fold": _spec("-b -s --bytes --spaces", valued="-w --width", numeric=True),
    "fmt": _spec("-c -s -t -u --crown-margin --split-only --tagged-paragraph --uniform-spacing",
                 valued="-w -p -g --width --prefix --goal", numeric=True),
    "expand": _spec("-i --initial", valued="-t --tabs", numeric=True),
    "unexpand": _spec("-a --all --first-only", valued="-t --tabs"),
    "pr": _spec("-a -d -m -n -r -t -T --columns=", valued="-h -l -o -w", numeric=True),
    "tsort": _spec(),
    "numfmt": _spec(any_flags=True, operands="text"),
    "expr": _spec(any_flags=True, operands="text"),
    # Not ``-o`` (writes on macOS) nor ``-i`` (takes a file there).
    "base64": _spec("-d -D --decode --ignore-garbage", valued="-w -b --wrap --break"),
    "diff": _spec("-u -c -q -r -N -i -w -b -B -a -y -s -t -p -E -Z --brief --recursive "
                  "--new-file --ignore-case --ignore-all-space --ignore-space-change "
                  "--ignore-blank-lines --text --side-by-side --report-identical-files "
                  "--expand-tabs --show-c-function --unified --unified= --context= "
                  "--color --color= --minimal --strip-trailing-cr --suppress-common-lines",
                  valued="-U -C -W -x --exclude --width"),
    "cmp": _spec("-b -l -s --print-bytes --verbose --quiet --silent", valued="-i -n"),
    "comm": _spec("-1 -2 -3 -i -z --check-order --nocheck-order --total",
                  valued="--output-delimiter"),
    "basename": _spec("-a -z --multiple --zero", valued="-s --suffix", operands="text"),
    "dirname": _spec("-z --zero", operands="text"),
    "realpath": _spec("-e -m -L -P -q -s -z --canonicalize-existing --canonicalize-missing "
                      "--logical --physical --quiet --strip --no-symlinks --zero",
                      valued="--relative-to --relative-base"),
    "readlink": _spec("-f -e -m -n -q -s -v -z --canonicalize --canonicalize-existing "
                      "--canonicalize-missing --no-newline --quiet --silent --verbose --zero"),
    "date": _spec("-u -R --utc --universal --rfc-email --iso-8601 --iso-8601= --rfc-3339=",
                  valued="-d --date", path_valued="-r --reference", operands="text",
                  check=_date_ok),
    "whoami": _spec(operands="none"),
    "id": _spec("-u -g -G -n -r -a --user --group --groups --name --real", operands="text"),
    "uname": _spec("-a -s -n -r -v -m -p -i -o --all --kernel-name --nodename "
                   "--kernel-release --kernel-version --machine --processor "
                   "--hardware-platform --operating-system", operands="none"),
    "hostname": _spec("-f -s -i -I -d -A --fqdn --short --ip-address --all-ip-addresses "
                      "--domain", operands="none"),
    "sleep": _spec(operands="text"),
    "seq": _spec("-w --equal-width", valued="-s -f --separator --format", operands="text"),
    **{name: _spec("-b -t -c -z --binary --text --check --tag --zero --quiet --status --strict "
                   "--warn --ignore-missing", valued="-a --algorithm" if name == "shasum" else "")
       for name in ("md5sum", "sha1sum", "sha256sum", "sha512sum", "shasum")},
    "column": _spec("-t -x -n -e -L -R --table --fillrows", valued="-s -c -o -N -W --separator "
                    "--output-separator --output-width --table-columns"),
    "strings": _spec("-a -d -f -w --all --data --print-file-name --include-all-whitespace",
                     valued="-n -t -e --bytes --radix --encoding", numeric=True),
    "hexdump": _spec("-b -c -C -d -o -x -v --canonical", valued="-n -s --length --skip"),
    "xxd": _spec("-a -b -c -e -E -i -p -u -C --autoskip --bits --ps --plain --uppercase",
                 valued="-l -s -g -o -n --len --seek --groupsize --offset --name",
                 max_operands=1),
    "od": _spec("-a -b -c -d -f -i -l -o -s -v -x --output-duplicates",
                valued="-A -j -N -t -w --address-radix --skip-bytes --read-bytes --format "
                       "--width"),
    "jq": _spec("-r -j -c -n -e -s -S -a -C -M -R --raw-output --join-output --compact-output "
                "--null-input --exit-status --slurp --sort-keys --ascii-output --color-output "
                "--monochrome-output --raw-input --tab --seq --raw-output0",
                valued="--indent", operands="pattern", check=_jq_ok),
    "pgrep": _spec("-f -l -a -x -i -n -o -c -v -w --full --list-name --list-full --exact "
                   "--ignore-case --newest --oldest --count --inverse",
                   valued="-u -U -g -G -P -s -t --euid --uid --group --parent --session",
                   operands="text"),
    "ps": _spec(any_flags=True, operands="text"),
    "uptime": _spec("-p -s --pretty --since", operands="none"),
    "free": _spec("-b -k -m -g -h -t -w -l --bytes --kilo --mega --giga --human --total "
                  "--wide --lohi --si", operands="none"),
    "nproc": _spec("--all", operands="none"),
    "groups": _spec(operands="text"),
    "arch": _spec(operands="none"),
    "locale": _spec("-a -m -c -k --all-locales --charmaps --category-name --keyword-name",
                    operands="text"),
    "cal": _spec(any_flags=True, operands="text"),
    "help": _spec("-d", operands="text"),
    # Off a terminal it prints without a pager; no flag that names a program or a file.
    "man": _spec("-k -f -a -w --apropos --whatis", valued="-S", operands="text", check=_man_ok),
    "fd": _FD, "fdfind": _FD,
    # Not ``-D`` nor ``-m`` (write files) nor ``-r`` (never ends).
    "lsof": _spec("-i -n -P -t -a -l -o -R -U", valued="-p -u -c -d", operands="text",
                  check=_lsof_ok),
    # Not ``-K`` (closes sockets), ``-D`` (writes), ``-F`` (reads a file), ``-N`` nor ``-r``.
    "ss": _spec("-n -a -l -o -e -m -p -i -s -t -u -d -w -x -S -H -O -0 -4 -6 --numeric --all "
                "--listening --options --extended --memory --processes --info --summary --tcp "
                "--udp --raw --unix --packet --no-header --oneline --ipv4 --ipv6",
                valued="-f -A --family --query", operands="text"),
    "netstat": _spec("-a -n -l -r -i -s -g -v -L -m", valued="-f -I", operands="text"),
    # One word names an interface to show; a second would change it.
    "ifconfig": _spec(operands="text", max_operands=1),
    "ip": _spec(operands="text", check=_ip_ok),
}

#: Programs that run code, but not when asked for their version alone.
VERSION_ONLY: dict[str, frozenset[str]] = {
    "python": _set("--version"), "python3": _set("--version"), "node": _set("--version -v")}

# ---------------------------------------------------------------- git

# Left out on purpose: ``ls-remote`` and ``remote show`` without ``-n``. They
# connect to the remote, through a program the configuration names.

#: Flags every read-only ``git`` subcommand below takes (from the log, diff
#: and show families); a subcommand adds its own.
_GIT_SHOW_FLAGS = (
    "--oneline --stat --stat= --shortstat --numstat --name-only --name-status --graph "
    "--decorate --decorate= --no-decorate --all --branches --branches= --tags --tags= "
    "--remotes --remotes= --no-merges --merges --first-parent --reverse --patch -p -u -s "
    "--no-patch --format= --pretty --pretty= --abbrev-commit --no-abbrev-commit --abbrev "
    "--abbrev= --date= --relative-date --since= --until= --after= --before= --author= "
    "--committer= --grep= -i --regexp-ignore-case --all-match --invert-grep --max-count= "
    "--skip= --follow --cached --staged --no-color --color --color= --word-diff "
    "--word-diff= --color-words --ignore-all-space -w -b --ignore-space-change "
    "--ignore-blank-lines --unified= --diff-filter= --find-renames --find-renames= -M -C "
    "--summary --raw --check --dirstat --dirstat= --left-right --cherry-pick --cherry-mark "
    "--boundary --topo-order --date-order --author-date-order --no-walk --no-ext-diff "
    "--no-textconv --minimal --patience --histogram --exit-code --quiet -q -z --full-index "
    "--binary --src-prefix= --dst-prefix= --no-prefix --relative --relative= --merge-base "
    "--source --parents --children --walk-reflogs -g --compact-summary --full-diff "
    "--simplify-by-decoration --ancestry-path -m --diff-merges= --no-renames --name-status "
    "--full-history --log-size --encoding= --expand-tabs --no-expand-tabs --notes "
    "--no-notes --show-notes --mailmap --use-mailmap --no-mailmap --remerge-diff -R "
    "--irreversible-delete -D --function-context -W --ita-invisible-in-index --pickaxe-all "
    "--pickaxe-regex --stdin")
_GIT_SHOW_VALUED = "-n -S -G --max-count --skip --since --until --author --grep"
GIT_SUBS: dict[str, Spec] = {}
for _name in ("log", "show", "whatchanged", "reflog"):
    # ``-L`` here only: elsewhere git does not take the word after it as its value.
    GIT_SUBS[_name] = _spec(_GIT_SHOW_FLAGS, valued=_GIT_SHOW_VALUED + " -L", attached="-U",
                            operands="text", numeric=True)
for _name in ("diff", "stash"):
    GIT_SUBS[_name] = _spec(_GIT_SHOW_FLAGS + (" --no-index" if _name == "diff" else ""),
                            valued=_GIT_SHOW_VALUED, attached="-U", operands="text",
                            numeric=True)
GIT_SUBS.update({
    "shortlog": _spec(_GIT_SHOW_FLAGS + " -n -e -c --email --numbered --committer --group=",
                      valued=_GIT_SHOW_VALUED.replace("-n ", ""), attached="-U",
                      operands="text", numeric=True),
    # It takes the diff flags too, ``--output`` among them: ``--abbrev``, ``--format`` and the
    # ``--*-parents`` have only the ``=`` form.
    "rev-list": _spec("--count --all --branches --tags --remotes --reverse --merges --no-merges "
                      "--first-parent --oneline --graph --pretty= --format= --abbrev-commit "
                      "--abbrev= --min-parents= --max-parents= --no-min-parents "
                      "--no-max-parents --full-history --dense --sparse --ancestry-path "
                      "--walk-reflogs --source",
                      valued="-n --max-count --skip --since --until --after --before --author "
                             "--committer --grep --max-age --min-age",
                      operands="text", numeric=True),
    "for-each-ref": _spec(valued="--count --sort --format --points-at --merged --no-merged "
                                 "--contains --no-contains", operands="text"),
    "worktree": _spec("--porcelain -v --verbose", valued="--expire", operands="text"),
    "status": _spec("-s -b -v -z --short --branch --long --verbose --show-stash "
                    "--ahead-behind --no-ahead-behind --renames --no-renames --porcelain "
                    "--porcelain= --untracked-files= --ignored --ignored= --column --no-column "
                    "-u -uno -uall -unormal", operands="text"),
    "ls-files": _spec("-c -d -m -o -i -s -u -k -z -t -v -f --cached --deleted --modified "
                      "--others --ignored --stage --unmerged --killed --exclude-standard "
                      "--full-name --error-unmatch --directory --no-empty-directory --eol "
                      "--abbrev --abbrev= --recurse-submodules --deduplicate --format= "
                      "--exclude=", valued="-x --exclude", operands="text"),
    "ls-tree": _spec("-r -t -d -l -z --name-only --name-status --object-only --full-name "
                     "--full-tree --abbrev --abbrev= --format= --long", operands="text"),
    "blame": _spec("-l -t -s -e -w -n -f -p -c -b --porcelain --line-porcelain --show-email "
                   "--show-name --show-number --root --show-stats --incremental --date= "
                   "--abbrev= --color-lines --color-by-age --minimal --progress "
                   "--no-progress -M -C", valued="-L --since -S", operands="text"),
    "rev-parse": _spec("--show-toplevel --abbrev-ref --abbrev-ref= --short --short= --verify "
                       "-q --quiet --git-dir --is-inside-work-tree --is-inside-git-dir "
                       "--show-prefix --show-cdup --symbolic --symbolic-full-name "
                       "--git-common-dir --absolute-git-dir --is-bare-repository "
                       "--is-shallow-repository --all --branches --tags --remotes "
                       "--show-superproject-working-tree --show-object-format "
                       "--show-object-format= --sq-quote --local-env-vars --default",
                       operands="text"),
    "cat-file": _spec("-t -s -p -e --batch-check --batch --allow-unknown-type --follow-symlinks"
                      " --batch-all-objects --unordered", operands="text"),
    "describe": _spec("--tags --always --long --abbrev= --dirty --dirty= --broken --all "
                      "--contains --exact-match --first-parent --match= --exclude= "
                      "--candidates=", operands="text"),
    "grep": _spec("-n -i -v -w -l -L -c -h -H -E -F -G -P -I -o -q -z -r -a "
                  "--cached --untracked --heading --break --name-only "
                  "--files-with-matches --files-without-match --count --all-match "
                  "--only-matching --line-number --column --ignore-case --word-regexp "
                  "--fixed-strings --extended-regexp --basic-regexp --perl-regexp --and "
                  "--or --not --full-name --recurse-submodules --show-function -p "
                  "--function-context -W --null --text --no-textconv --quiet "
                  "--invert-match --max-depth= --color --color= --no-color --threads=",
                  valued="-e -A -B -C -m --max-count --after-context --before-context "
                         "--context --max-depth", path_valued="-f", operands="text",
                  numeric=True),
    "merge-base": _spec("--is-ancestor --all --octopus --fork-point --independent -a",
                        operands="text"),
    "name-rev": _spec("--name-only --tags --all --always --no-undefined --refs= "
                      "--exclude=", operands="text"),
    "count-objects": _spec("-v -H --verbose --human-readable", operands="none"),
    "branch": _spec("-a -r -v -vv -l --list --all --remotes --verbose --show-current "
                    "--contains --contains= --no-contains --no-contains= --merged --merged= "
                    "--no-merged --no-merged= --format= --points-at --points-at= --color "
                    "--color= --no-color --column --no-column -i --ignore-case --abbrev= "
                    "--no-abbrev", valued="--sort", operands="text"),
    "tag": _spec("-l --list -n --contains --contains= --no-contains --no-contains= --merged "
                 "--merged= --no-merged --no-merged= --points-at --points-at= --format= --color "
                 "--color= -i --ignore-case --column --no-column", valued="--sort",
                 operands="text", numeric=True),
    "remote": _spec("-v --verbose -n", operands="text"),
    "config": _spec("--get --get-all --get-regexp --list -l --global --local --system "
                    "--worktree --show-origin --show-scope --null -z --name-only --type= "
                    "--bool --int --path --includes --no-includes --default=",
                    operands="text"),
})
#: Global ``git`` options a read-only command may carry before its
#: subcommand (``-C`` takes a directory). Not ``-c`` / ``--config-env`` /
#: ``--exec-path`` / ``--git-dir`` / ``-p`` (a configured pager).
GIT_GLOBAL = frozenset({"--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs",
                         "--no-replace-objects", "--glob-pathspecs", "--noglob-pathspecs",
                         "--icase-pathspecs", "--no-advice", "--bare"})


#: Flags that make ``git branch`` and ``git tag`` list; each takes the next
#: word, if there is one, for the commit it compares with.
_GIT_LISTS_BY = frozenset({"--merged", "--no-merged", "--contains", "--no-contains",
                           "--points-at"})


def git_operands_ok(sub: str, flags: list[tuple[str, str | None]],
                    operands: list[Word]) -> bool:
    names = {f for f, _v in flags}
    words = [w.text for w in operands]
    if sub in ("branch", "tag", "for-each-ref") and any(
            name == "--format" and "signature" in (value or "") for name, value in flags):
        return False  # git runs the configured ``gpg`` program for it
    if sub in ("branch", "tag") and not names & {"-l", "--list"}:
        # Any other operand creates a branch or a tag.
        return len(words) <= sum(f in _GIT_LISTS_BY and v is None for f, v in flags)
    if sub == "worktree":
        return words == ["list"]
    if sub == "remote":
        # ``show`` asks the remote unless told not to.
        return not words or (words[0] == "get-url" and len(words) <= 2) or (
            words[0] == "show" and "-n" in names and len(words) == 2)
    if sub == "config":
        return bool(names & {"--get", "--get-all", "--get-regexp", "--list", "-l"})
    if sub == "stash":
        return words[:1] in (["list"], ["show"])
    if sub == "reflog":
        return not words or words[0] not in ("expire", "delete", "drop")
    return True


#: The read-only ``docker`` subcommands. No flag comes before one: ``-H``,
#: ``--context`` and ``--config`` choose another daemon.
DOCKER_SUBS: dict[str, Spec] = {
    "ps": _spec("-a -q -l -s --all --quiet --latest --size --no-trunc",
                valued="-f -n --filter --last --format", operands="none"),
    "images": _spec("-a -q --all --quiet --digests --no-trunc --tree",
                    valued="-f --filter --format", operands="text"),
    "logs": _spec("-f -t --follow --timestamps --details", valued="-n --tail --since --until",
                  operands="text"),
    "inspect": _spec("-s --size", valued="-f --format --type", operands="text"),
}


# ---------------------------------------------------------------- parsing flags


#: A glob whose expansion, read as a flag, could only name a program by a
#: file extension (``*.py``): no ``/`` and a literal ``.ext`` at the end.
_EXTENSION_GLOB = re.compile(r"[^/]*[*?\]]\.[\w.-]+")


def _glob_value_ok(spec: Spec, word: Word) -> bool:
    """``word`` (a :attr:`Spec.glob_valued` flag's separate value) may
    stay an unquoted glob: whatever it expands to stays a harmless value
    or an operand inside the directory."""
    if word.expands or word.brace or word.tilde:
        return False
    return word.plain or not word.lead_glob or spec.lead_glob or bool(
        _EXTENSION_GLOB.fullmatch(word.text))


def parse_flags(spec: Spec, words: Sequence[Word]
                ) -> tuple[list[tuple[str, str | None]], list[Word]] | None:
    """``(flags with their values, operands)`` when every flag is on the
    spec's list; ``None`` otherwise."""
    flags: list[tuple[str, str | None]] = []
    operands: list[Word] = []
    i, ended = 0, False
    while i < len(words):
        word = words[i]
        a = word.text
        if ended or spec.any_flags or a == "-" or not a.startswith("-"):
            operands.append(word)
            i += 1
            continue
        if spec.flags_first and operands:
            return None
        if not word.plain:
            # ``--include=*.py``: whatever it expands to keeps its flag.
            name, eq, value = a.partition("=")
            if not eq or name not in spec.glob_valued or word.expands or word.brace or (
                    re.search(r"[*?\[]", name)):
                return None
            flags.append((name, value))
            i += 1
            continue
        if a == "--":
            ended = True
            i += 1
            continue
        if spec.numeric and re.fullmatch(r"-\d+", a):
            flags.append((a, None))
            i += 1
            continue
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if name in spec.valued:
                if not eq:
                    i += 1
                    if i >= len(words) or not (words[i].plain or (
                            name in spec.glob_valued and _glob_value_ok(spec, words[i]))):
                        return None
                    value = words[i].text
                flags.append((name, value))
            elif (eq and f"{name}=" in spec.flags) or (not eq and (
                    name in spec.flags or f"{name}=" in spec.flags)):
                flags.append((name, value if eq else None))
            else:
                return None
            i += 1
            continue
        if a in spec.flags:  # a multi-letter short flag (``-uno``, ``-vv``)
            flags.append((a, None))
            i += 1
            continue
        j = 1
        while j < len(a):
            flag = f"-{a[j]}"
            if flag in spec.attached:
                flags.append((flag, a[j + 1:] or None))
                break
            if flag in spec.valued:
                value = a[j + 1:]
                if not value:
                    i += 1
                    if i >= len(words) or not (words[i].plain or (
                            flag in spec.glob_valued and _glob_value_ok(spec, words[i]))):
                        return None
                    value = words[i].text
                flags.append((flag, value))
                break
            if flag not in spec.flags:
                return None
            flags.append((flag, None))
            j += 1
        i += 1
    return flags, operands


# ---------------------------------------------------------------- xargs, timeout and find

#: Programs ``xargs`` may run in a read-only command: whatever words its
#: input adds, they cannot write a file or run a program.
XARGS_TARGETS = frozenset({"wc", "cat", "head", "tail", "grep", "egrep", "fgrep", "ls",
                           "file", "stat", "du", "md5sum", "sha1sum", "sha256sum", "echo",
                           "printf"})
XARGS_FLAGS = frozenset({"-0", "-r", "-t", "--null", "--no-run-if-empty", "--verbose"})
XARGS_VALUED = frozenset({"-n", "-L", "-d", "-s", "-P"})
XARGS_LONG = ("--max-args=", "--max-lines=", "--delimiter=", "--max-chars=", "--max-procs=")

#: ``timeout``'s first operand; the words after it are the command it runs.
TIMEOUT_DURATION = re.compile(r"\d+(?:\.\d+)?[smhd]?")

#: ``find`` primaries that only test or print; those taking a value, and
#: of those the ones whose value is a path. Anything else (``-exec``,
#: ``-delete``, ``-fprint``, ``-files0-from`` ...) is not read-only.
FIND_FLAGS = frozenset("""-print -print0 -prune -o -a -or -and -not ! ( ) , -empty -readable
    -writable -executable -depth -xdev -mount -true -false -ls -nouser -nogroup -quit
    -noleaf -ignore_readdir_race -daystart""".split())
FIND_VALUED = frozenset("""-name -iname -path -ipath -wholename -iwholename -regex -iregex
    -type -xtype -maxdepth -mindepth -size -mtime -mmin -atime -amin -ctime -cmin -user -group
    -uid -gid -perm -links -inum -regextype -printf -used -lname -ilname -fstype""".split())
FIND_PATH_VALUED = frozenset({"-newer", "-anewer", "-cnewer", "-samefile"})
#: ``-newerXY``: ``Y`` is ``t`` for a time, else a time of the file named.
FIND_NEWER_TIME = re.compile(r"-newer[aBcm]t")
FIND_NEWER_FILE = re.compile(r"-newer[aBcm][aBcm]")
