"""Launch the learning project without requiring PowerShell scripts."""

import argparse
from pathlib import Path
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the offline webpage extraction project")
    commands = parser.add_subparsers(dest="action", required=True)
    extract = commands.add_parser("extract", help="extract a local HTML file")
    extract.add_argument("input", nargs="?", default="samples/python_blurb.html")
    extract.add_argument("--xpath")
    extract.add_argument("--output")
    extract.add_argument("--text-output")
    extract.add_argument("--show-candidates", action="store_true")
    evaluate = commands.add_parser("evaluate", help="compare with expected正文")
    evaluate.add_argument("input", nargs="?", default="samples/python_blurb.html")
    evaluate.add_argument("--expected", default="samples/python_blurb.expected.json")
    evaluate.add_argument("--output")
    inspect = commands.add_parser("inspect", help="inspect matched DOM elements and their ancestors")
    inspect.add_argument("input", nargs="?", default="samples/python_appetite_zh.html")
    inspect.add_argument("--xpath", default="//h1")
    inspect.add_argument("--limit", type=int, default=5)
    inspect.add_argument("--ancestors", action="store_true")
    batch = commands.add_parser("batch", help="evaluate multiple frozen webpages")
    batch.add_argument("manifest", nargs="?", default="samples/evaluation_manifest.json")
    batch.add_argument("--output", default="outputs/batch_report.json")
    batch.add_argument("--report", default="outputs/batch_report.md")
    reuse = commands.add_parser("reuse", help="apply one frozen rule across same-layout pages")
    reuse.add_argument("config", nargs="?", default="samples/sphinx_reuse.json")
    reuse.add_argument("--output-dir", default="outputs/rule_reuse")
    cluster = commands.add_parser('cluster', help='compare DOM structures on development pages')
    cluster.add_argument('manifest')
    cluster.add_argument('--threshold', type=float, required=True)
    cluster.add_argument('--feature-mode', choices=('full-counts', 'full-presence', 'full-capped',
                                                    'suffix-presence', 'suffix-capped', 'semantic-presence'),
                         default='full-counts')
    cluster.add_argument('--output', required=True)
    cluster.add_argument('--report', required=True)
    agent = commands.add_parser('agent', help='replay a bounded reference-only rule Agent')
    agent.add_argument('manifest')
    agent.add_argument('--provider', choices=('replay', 'ccswitch'), default='replay')
    agent.add_argument('--replay')
    agent.add_argument('--output', required=True)
    agent.add_argument('--max-attempts', type=int, default=3)
    agent.add_argument('--execution-timeout', type=float, default=5.0)
    agent.add_argument('--total-timeout', type=float, default=60.0)
    agent.add_argument('--max-output-tokens', type=int, default=1024)
    commands.add_parser("test", help="run the regression suite")
    stage3 = commands.add_parser('stage3-rules', help='offline cluster rule registration and rollback demonstration')
    stage3.add_argument('operation', choices=('prepare', 'run', 'finish-lifecycle'))
    stage3.add_argument('--directory', default='outputs/stage3_rules.v2')
    release = commands.add_parser('cluster-release', help='offline multi-page cluster releases and monitoring')
    release.add_argument('operation', choices=('plan','run','lifecycle','monitor'))
    release.add_argument('--directory', default='outputs/stage3_multi.v1')
    release.add_argument('--manifest')
    episode = commands.add_parser('cluster-episode', help='offline cluster role trajectories and replay')
    episode.add_argument('operation', choices=('prepare','regression','run','replay'))
    episode.add_argument('--directory', default='outputs/stage4_episodes.v2')
    args = parser.parse_args()

    if args.action == 'cluster-episode':
        arguments = ['-m','tools.stage4_episodes',args.operation,'--directory',args.directory]
    elif args.action == 'cluster-release':
        arguments = ['-m','tools.stage3_multi',args.operation,'--directory',args.directory]
        if args.manifest:arguments.extend(['--manifest',args.manifest])
    elif args.action == 'stage3-rules':
        arguments = ['-m', 'tools.stage3_rules', args.operation, '--directory', args.directory]
    elif args.action == "test":
        arguments = ["-m", "unittest", "discover", "-s", "tests", "-v"]
    elif args.action == 'agent':
        arguments = ['-m', 'src.webextractor.agent_cli', args.manifest,
                     '--provider', args.provider, '--output', args.output,
                     '--max-attempts', str(args.max_attempts),
                     '--execution-timeout', str(args.execution_timeout),
                     '--total-timeout', str(args.total_timeout),
                     '--max-output-tokens', str(args.max_output_tokens)]
        if args.replay is not None:
            arguments.extend(['--replay', args.replay])
    elif args.action == 'cluster':
        arguments = ['-m', 'src.webextractor.dom_similarity', args.manifest,
                     '--threshold', str(args.threshold), '--feature-mode', args.feature_mode,
                     '--output', args.output, '--report', args.report]
    elif args.action == "reuse":
        arguments = ["-m", "src.webextractor.rule_reuse", args.config, "--output-dir", args.output_dir]
    elif args.action == "batch":
        arguments = ["-m", "src.webextractor.batch_evaluate", args.manifest,
                     "--output", args.output, "--report", args.report]
    elif args.action == "inspect":
        arguments = ["-m", "src.webextractor.inspect_dom", args.input,
                     "--xpath", args.xpath, "--limit", str(args.limit)]
        if args.ancestors:
            arguments.append("--ancestors")
    elif args.action == "extract":
        arguments = ["-m", "src.webextractor.cli", args.input]
        for name in ("xpath", "output", "text_output"):
            value = getattr(args, name)
            if value:
                arguments.extend(["--" + name.replace("_", "-"), value])
        if args.show_candidates:
            arguments.append("--show-candidates")
    else:
        arguments = ["-m", "src.webextractor.evaluate", args.input, args.expected]
        if args.output:
            arguments.extend(["--output", args.output])

    return subprocess.run(
        [sys.executable, *arguments], cwd=Path(__file__).resolve().parent, check=False
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
