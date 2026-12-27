import argparse
import pathlib
import sys
import tempfile

from . import __version__, runs
from .converter import convert
from .doctor import doctor
from .kaggle_cli import KaggleError, pull_notebook
from .merge import merge
from .reverse import reverse
from .state import load_manifest
from .sync import sync
from .targets import get_target
from .trace import trace

_EPILOG = """commands:
  sync      update a generated notebook after local changes
  merge     bring edits made in the notebook back into the repository
  reverse   extract a notebook's files into a new directory
  doctor    check the repository before spending cloud time
  run       run a local command on Kaggle and fetch the results
  logs      follow a run's Kaggle log live
  collect   fetch results of runs started with --detach
  sweep     run one command with several settings and compare results
  trace     translate a notebook error to your local files and lines

Use 'repo2nb COMMAND --help' for details."""


def _convert_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb",
        description="Convert a local repository into a reproducible Jupyter Notebook for Kaggle/Colab.",
        epilog=_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"repo2nb {__version__}")
    parser.add_argument("repo_path", nargs="?", type=pathlib.Path,
                        help="Repository directory to convert.")
    parser.add_argument("--output", "-o", type=pathlib.Path, help="Output .ipynb path")
    parser.add_argument("--target", choices=["kaggle", "colab"], default="kaggle",
                        help="Target platform (default: kaggle)")
    parser.add_argument("--omit-instructions", action="store_true",
                        help="Omit warning cells and instructional cheat sheets.")
    parser.add_argument("--ignore-extra", type=str,
                        help="Extra file extensions to ignore completely (e.g. '.mp4 .yaml').")
    parser.add_argument("--include", type=str,
                        help="File extensions to force include (e.g. '.csv .json').")
    parser.add_argument("--no-deps", action="store_true",
                        help="Skip dependency auto-detection and the pip install cell.")
    parser.add_argument("--tour", action="store_true",
                        help="Order files by their imports and explain each one, for teaching.")
    return parser


def _reverse_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb reverse",
        description="Extract files from a repo2nb-generated notebook back into a directory (nb2repo).",
    )
    parser.add_argument("notebook_path", type=pathlib.Path, help="Notebook to extract files from.")
    parser.add_argument("--output", "-o", type=pathlib.Path,
                        help="Output directory (default: <notebook name> without extension).")
    parser.add_argument("--force", action="store_true",
                        help="Allow writing into a non-empty output directory.")
    return parser


def _sync_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb sync",
        description="One-directional incremental sync (repo -> notebook). Edits made on Kaggle are "
                    "NOT merged back; run 'repo2nb merge' first to bring them into your repo.",
    )
    parser.add_argument("repo_path", type=pathlib.Path, help="Repository directory.")
    parser.add_argument("--notebook", type=pathlib.Path,
                        help="Target notebook path (default: path recorded at last generation).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would change without touching anything.")
    parser.add_argument("--force", action="store_true",
                        help="Overwrite files that were edited inside the notebook.")
    return parser


def _merge_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb merge",
        description="Bring edits made in the notebook back into the repository. Files changed on both "
                    "sides get a three-way merge.",
    )
    parser.add_argument("repo_path", type=pathlib.Path, help="Repository directory.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("notebook", nargs="?", type=pathlib.Path,
                        help="Edited notebook (default: path recorded at last generation).")
    source.add_argument("--pull", metavar="OWNER/NOTEBOOK",
                        help="Download the edited notebook from Kaggle first.")
    parser.add_argument("--on-conflict", choices=["markers", "copy", "abort"], default="markers",
                        help="Write Git-style markers (default), save the notebook version next to the "
                             "file, or change nothing.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change.")
    return parser


def _doctor_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb doctor",
        description="Look for secrets, missing data, local-only paths and dependency problems.",
    )
    parser.add_argument("repo_path", type=pathlib.Path, help="Repository directory.")
    parser.add_argument("--ignore-extra", type=str, help="Same as for conversion.")
    parser.add_argument("--include", type=str, help="Same as for conversion.")
    return parser


def _trace_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb trace", description="Translate a notebook error to your local files and lines.",
    )
    parser.add_argument("repo_path", type=pathlib.Path, help="Repository directory.")
    parser.add_argument("log", nargs="?", help="Log file, or '-' to paste (default: the latest run's log).")
    return parser


def _hours(value: str) -> float:
    hours = float(value)
    if not 0 < hours <= 24:
        raise argparse.ArgumentTypeError("must be between 0 and 24")
    return hours


def _add_kaggle_options(parser):
    parser.add_argument("repo_path", type=pathlib.Path, help="Repository directory.")
    parser.add_argument("--kernel", metavar="OWNER/NOTEBOOK",
                        help="Kaggle notebook to use (default: YOU/REPO-run). Remembered.")
    parser.add_argument("--gpu", action=argparse.BooleanOptionalAction, help="Use a GPU. Remembered.")
    parser.add_argument("--accelerator", help="Kaggle accelerator name. Remembered.")
    parser.add_argument("--internet", action=argparse.BooleanOptionalAction,
                        help="Internet access, needed to install packages (default: on). Remembered.")
    parser.add_argument("--dataset", action="append", dest="datasets", metavar="OWNER/NAME",
                        help="Attach a Kaggle dataset; repeatable. Remembered.")
    parser.add_argument("--competition", action="append", dest="competitions", metavar="NAME",
                        help="Attach competition data; repeatable. Remembered.")
    parser.add_argument("--max-hours", type=_hours, default=11.5, dest="hours",
                        help="Interrupt the command after this long so its outputs are kept (default: 11.5).")
    parser.add_argument("--skip-checks", action="store_true", help="Run even if the preflight check fails.")
    parser.add_argument("--output", "-o", type=pathlib.Path)


def _run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb run", usage="repo2nb run REPO [options] -- COMMAND ...",
        description="Run a command on Kaggle in a private notebook, show its log live "
                    "and download the results.",
    )
    _add_kaggle_options(parser)
    parser.add_argument("--resume", action="store_true",
                        help="Restore the last run's output files first. Repeats its command if none is given.")
    parser.add_argument("--detach", action="store_true", help="Do not wait; use 'repo2nb collect' later.")
    return parser


def _logs_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb logs",
        description="Show a run's Kaggle log and keep following it until the run ends or you press Ctrl+C. "
                    "Stopping does not stop the run.",
    )
    parser.add_argument("target", nargs="?", default=".", metavar="REPO or OWNER/NOTEBOOK",
                        help="Repository to follow the latest run of (default: current directory), "
                             "or a Kaggle notebook, optionally with /VERSION.")
    return parser


def _collect_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb collect", description="Wait for detached runs and download their results.",
    )
    parser.add_argument("repo_path", type=pathlib.Path, help="Repository directory.")
    return parser


def _sweep_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo2nb sweep", usage="repo2nb sweep REPO --param lr=0.1,0.01 [options] -- COMMAND ...",
        description="Run a command once per combination of settings and collect the results in a table.",
    )
    _add_kaggle_options(parser)
    parser.add_argument("--param", action="append", required=True, dest="params", metavar="NAME=A,B",
                        help="Values to try; repeatable. Replaces {NAME} in the command, or adds --NAME VALUE.")
    parser.add_argument("--metric", action="append", default=[], dest="metrics", metavar="NAME",
                        help="Take the last 'NAME: number' from the log; repeatable. "
                             "Numbers in a metrics.json output are always collected.")
    parser.add_argument("--max-runs", type=int, default=10, help="Refuse larger sweeps (default: 10).")
    parser.add_argument("--parallel", type=int, default=2, help="Runs at the same time (default: 2).")
    parser.add_argument("--dry-run", action="store_true", help="List the runs without starting them.")
    return parser


def _split_extensions(value: str) -> set:
    return set(value.replace(",", " ").split()) if value else set()


def _parse(parser, argv):
    args = parser.parse_args(argv)
    if not args.repo_path.is_dir():
        parser.error(f"'{args.repo_path}' does not exist or is not a directory")
    return args


def _split_command(argv: list) -> tuple[list, list]:
    if "--" not in argv:
        return argv, []
    at = argv.index("--")
    return argv[:at], argv[at + 1:]


def _reverse_command(argv):
    args = _reverse_parser().parse_args(argv)
    reverse(args.notebook_path, args.output or pathlib.Path(args.notebook_path.stem), force=args.force)


def _sync_command(argv):
    args = _sync_parser().parse_args(argv)
    sync(args.repo_path, notebook_path=args.notebook, dry_run=args.dry_run, force=args.force)


def _merge_command(argv):
    args = _parse(_merge_parser(), argv)
    if not args.pull:
        return merge(args.repo_path, args.notebook, args.dry_run, args.on_conflict)
    with tempfile.TemporaryDirectory(prefix="repo2nb-") as folder:
        return merge(args.repo_path, pull_notebook(args.pull, folder), args.dry_run, args.on_conflict)


def _doctor_command(argv):
    args = _parse(_doctor_parser(), argv)
    return doctor(args.repo_path, _split_extensions(args.ignore_extra), _split_extensions(args.include))


def _trace_command(argv):
    args = _parse(_trace_parser(), argv)
    prefix = get_target("kaggle").WORKDIR_PREFIX
    if args.log:
        manifest = load_manifest(args.repo_path)
        files = manifest.get("files", {})
        prefix = get_target(manifest.get("target", "kaggle")).WORKDIR_PREFIX
        text = sys.stdin.read() if args.log == "-" else \
            pathlib.Path(args.log).read_text(encoding="utf-8", errors="replace")
    else:
        text, files = runs.trace_latest(args.repo_path)
    report = trace(text, args.repo_path, files, prefix)
    print("\n".join(report) if report else "[repo2nb] No error from your project's files was found.")


def _run_command(argv):
    options, command = _split_command(argv)
    args = vars(_parse(_run_parser(), options))
    return runs.run(args.pop("repo_path"), command, **args)


def _logs_command(argv):
    return runs.show_logs(_logs_parser().parse_args(argv).target)


def _collect_command(argv):
    return runs.collect_pending(_parse(_collect_parser(), argv).repo_path)


def _sweep_command(argv):
    options, command = _split_command(argv)
    args = vars(_parse(_sweep_parser(), options))
    return runs.sweep(args.pop("repo_path"), command, **args)


_COMMANDS = {
    "reverse": _reverse_command, "sync": _sync_command, "merge": _merge_command,
    "doctor": _doctor_command, "trace": _trace_command, "run": _run_command,
    "collect": _collect_command, "sweep": _sweep_command, "logs": _logs_command,
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)

    # Manual dispatch instead of argparse subparsers: an optional leading positional
    # (repo_path) can't coexist with subparsers in one parser. Gotcha: a local folder
    # named like a command ('sync', 'run', ...) is treated as the command — use './sync'.
    command = argv[0] if argv else None

    handler = _COMMANDS.get(command)
    if handler:
        try:
            succeeded = handler(argv[1:])
        except (KaggleError, FileNotFoundError, ValueError) as error:
            sys.exit(f"[repo2nb] {str(error).removeprefix('[repo2nb] ')}")
        except KeyboardInterrupt:
            hint = " Runs already started continue on Kaggle; follow one with 'repo2nb logs' " \
                   "or get the results with 'repo2nb collect'." \
                if command in ("run", "sweep", "collect", "logs") else ""
            sys.exit(f"\n[repo2nb] Interrupted.{hint}")
        if succeeded is False:
            sys.exit(1)
    else:
        args = _convert_parser().parse_args(argv)
        if not args.repo_path:
            _convert_parser().error("the following arguments are required: repo_path")
        if not args.repo_path.is_dir():
            sys.exit(f"[repo2nb] Repository path '{args.repo_path}' does not exist or is not a directory.")
        output = args.output or pathlib.Path(f"{args.repo_path.name}.ipynb")
        convert(
            args.repo_path,
            output,
            omit_instructions=args.omit_instructions,
            ignore_extra=_split_extensions(args.ignore_extra),
            include=_split_extensions(args.include),
            target_name=args.target,
            deps=not args.no_deps,
            tour=args.tour,
        )


if __name__ == "__main__":
    main()
