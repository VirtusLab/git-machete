import pathlib
import re
from typing import Dict

import pytest

from tests.cli_runner import rewrite_branch_layout_file
from tests.git_repository import check_out, commit, create_repo, get_current_commit_hash, new_branch, set_git_config_key
from tests.shell import popen

test_cases: Dict[str, str] = {
    "git machete ":
        "add advance anno completion delete-unmanaged diff discover edit file fork-point github gitlab "
        "go help is-managed list log reapply rename show slide-out squash status traverse update version",
    "git machete -":
        "--debug -h --help -v --verbose --version",
    "git machete a":
        "add advance anno",
    "git machete add ":
        "drop-constraint",
    "git machete add -":
        "-R --as-first-child --as-root --debug -f -h --help -o --onto -v --verbose -y --yes",
    "git machete add -o ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete add --onto ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete add --onto=":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    # Mutex: with --as-root on the cmdline,
    # `-f`/`--as-first-child` and `-o`/`--onto` MUST NOT be suggested.
    "git machete add --as-root -":
        "--debug -h --help -v --verbose -y --yes",
    # Mutex: with --as-root and -f (== --as-first-child) on the cmdline,
    # `-o`/`--onto` MUST NOT be suggested (mutex with --as-root).
    "git machete add --as-root -f -":
        "--debug -h --help -v --verbose -y --yes",
    # Same mutex case as above, expressed with short flags `-R -f`;
    # `-o`/`--onto` MUST NOT be suggested.
    "git machete add -R -f -":
        "--debug -h --help -v --verbose -y --yes",
    "git machete advance -":
        "--debug -h --help -v --verbose -y --yes",
    "git machete anno -":
        "-H -L -b --branch --debug -h --help --sync-github-prs --sync-gitlab-mrs -v --verbose",
    "git machete anno -b ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete anno --branch ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete anno --branch=":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    # Mutex: with --sync-github-prs (== -H) on the cmdline,
    # `-L`/`--sync-gitlab-mrs` MUST NOT be suggested.
    "git machete anno --sync-github-prs -":
        "-b --branch --debug -h --help -v --verbose",
    # Mutex: with --sync-gitlab-mrs (== -L) on the cmdline,
    # `-H`/`--sync-github-prs` MUST NOT be suggested.
    "git machete anno --sync-gitlab-mrs -":
        "-b --branch --debug -h --help -v --verbose",
    "git machete completion ":
        "bash fish zsh",
    "git machete delete-unmanaged -":
        "--debug -h --help -v --verbose -y --yes",
    "git machete d ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete diff ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete discover -":
        "-C --checked-out-since --debug -h --help -l --list-commits -r --roots -v --verbose -y --yes",
    "git machete discover --roots=":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete discover --roots ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete discover -r ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete discover --roots=ma":
        "master",
    "git machete discover --roots=develop,ma":
        "develop,master",
    "git machete discover --roots develop,ma":
        "develop,master",
    "git machete discover -r develop,ma":
        "develop,master",
    "git machete discover --roots=develop,master,hot":
        "develop,master,hotfix/add-trigger",
    "git machete discover --roots=develop,d":
        "develop,drop-constraint",
    "git machete discover --roots=develop,":
        "develop,allow-ownership-link develop,build-chain develop,call-ws "
        "develop,drop-constraint develop,hotfix/add-trigger develop,master",
    "git machete e":
        "edit",
    "git machete f":
        "file fork-point",
    "git machete fork-point ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete fork-point -":
        "--debug --explain -h --help --inferred --override-to "
        "--override-to-inferred --override-to-parent --unset-override -v --verbose",
    "git machete fork-point --inferred ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    # Mutex: with --inferred on the cmdline,
    # `--override-to=`, `--override-to-parent`, `--override-to-inferred`,
    # `--unset-override` MUST NOT be suggested.
    # `--explain` IS allowed alongside `--inferred`.
    "git machete fork-point --inferred -":
        "--debug --explain -h --help -v --verbose",
    # Mutex: with --explain on the cmdline,
    # `--override-to=`, `--override-to-parent`, `--override-to-inferred`,
    # `--unset-override` MUST NOT be suggested.
    "git machete fork-point --explain -":
        "--debug -h --help --inferred -v --verbose",
    # Mutex: with --override-to-parent on the cmdline,
    # `--explain`, `--inferred`, `--override-to=`,
    # `--override-to-inferred`, `--unset-override` MUST NOT be suggested.
    "git machete fork-point --override-to-parent -":
        "--debug -h --help -v --verbose",
    # Mutex: with --override-to-inferred on the cmdline,
    # `--explain`, `--inferred`, `--override-to=`,
    # `--override-to-parent`, `--unset-override` MUST NOT be suggested.
    "git machete fork-point --override-to-inferred -":
        "--debug -h --help -v --verbose",
    "git machete fork-point --override-to=":
        "HEAD allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete fork-point --unset-override ":
        "develop",
    "git machete github ":
        "anno-prs checkout-prs create-pr restack-pr retarget-pr update-pr-descriptions",
    "git machete github anno-prs -":
        "--debug -h --help -v --verbose --with-urls",
    "git machete github checkout-prs -":
        "--all --by --debug -h --help --mine -v --verbose",
    "git machete github create-pr -":
        "-U --debug --draft -h --help --title --update-related-descriptions -v --verbose -y --yes",
    "git machete github restack-pr -":
        "-U --debug -h --help --update-related-descriptions -v --verbose",
    "git machete github retarget-pr --":
        "--branch --debug --help --ignore-if-missing --update-related-descriptions --verbose",
    "git machete github retarget-pr -b ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete github update-pr-descriptions -":
        "--all --by --debug -h --help --mine --related -v --verbose",
    "git machete gitlab ":
        "anno-mrs checkout-mrs create-mr restack-mr retarget-mr update-mr-descriptions",
    "git machete gitlab anno-mrs -":
        "--debug -h --help -v --verbose --with-urls",
    "git machete gitlab checkout-mrs -":
        "--all --by --debug -h --help --mine -v --verbose",
    "git machete gitlab create-mr -":
        "-U --debug --draft -h --help --title --update-related-descriptions -v --verbose -y --yes",
    "git machete gitlab restack-mr -":
        "-U --debug -h --help --update-related-descriptions -v --verbose",
    "git machete gitlab retarget-mr --":
        "--branch --debug --help --ignore-if-missing --update-related-descriptions --verbose",
    "git machete gitlab retarget-mr -b ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete gitlab update-mr-descriptions -":
        "--all --by --debug -h --help --mine --related -v --verbose",
    "git machete g ":
        "down first last next prev root up",
    "git machete go ":
        "down first last next prev root up",
    "git machete help ":
        "add advance anno completion config delete-unmanaged diff discover edit file fork-point format github gitlab "
        "go help hooks is-managed list log reapply rename show slide-out squash status traverse update version",
    "git machete is-managed ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete list ":
        "addable childless managed slidable slidable-after unmanaged with-overridden-fork-point",
    "git machete l ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete log ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete reapply -":
        "--debug -f --fork-point -h --help -v --verbose",
    "git machete reapply --fork-point ":
        "HEAD allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete rename -":
        "-b --branch --debug -h --help --repoint-tracking -v --verbose",
    "git machete rename -b ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete rename --branch ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete rename --branch=":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    "git machete s -":
        "-L --color --debug -h --help -l --list-commits --list-commits-with-hashes "
        "--no-detect-squash-merges --squash-merge-detection -v --verbose",
    "git machete show ":
        "current down first last next prev root up",
    "git machete slide-out ":
        "allow-ownership-link build-chain call-ws develop hotfix/add-trigger master",
    # slide-out now suggests all managed branches (not just a valid chain),
    # excluding the ones already given earlier on the command line.
    "git machete slide-out develop ":
        "allow-ownership-link build-chain call-ws hotfix/add-trigger master",
    # A branch name containing a slash is excluded just like any other.
    "git machete slide-out hotfix/add-trigger ":
        "allow-ownership-link build-chain call-ws develop master",
    # Several branches already given: all of them are excluded from the suggestions.
    "git machete slide-out call-ws develop ":
        "allow-ownership-link build-chain hotfix/add-trigger master",
    # All-but-one already given: only the remaining managed branch is suggested.
    "git machete slide-out allow-ownership-link build-chain call-ws develop hotfix/add-trigger ":
        "master",
    "git machete slide-out -":
        "-M -d --debug --delete --down-fork-point -h --help --merge -n "
        "--no-edit-merge --no-interactive-rebase --no-rebase --removed-from-remote -v --verbose",
    "git machete slide-out --down-fork-point=":
        "HEAD allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    # Mutex: with --merge on the cmdline, `-d`/`--down-fork-point=`,
    # `--no-rebase`, `--no-interactive-rebase`, `--removed-from-remote`
    # MUST NOT be suggested.
    "git machete slide-out --merge -":
        "--debug --delete -h --help -n --no-edit-merge -v --verbose",
    # Same mutex case as above, expressed with the short flag `-M`.
    "git machete slide-out -M -":
        "--debug --delete -h --help -n --no-edit-merge -v --verbose",
    # Mutex: with -n on the cmdline,
    # `--no-edit-merge`, `--no-interactive-rebase`, `--removed-from-remote`
    # MUST NOT be suggested.
    "git machete slide-out -n -":
        "-M -d --debug --delete --down-fork-point -h --help --merge --no-rebase -v --verbose",
    # Mutex: with --no-rebase on the cmdline,
    # `-d`/`--down-fork-point=`, `-M`/`--merge`, `--no-edit-merge`,
    # `--no-interactive-rebase`, `--removed-from-remote`
    # MUST NOT be suggested.
    "git machete slide-out --no-rebase -":
        "--debug --delete -h --help -n -v --verbose",
    # Mutex: with --removed-from-remote on the cmdline,
    # `-d`/`--down-fork-point=`, `-M`/`--merge`, `-n`, `--no-edit-merge`,
    # `--no-interactive-rebase`, `--no-rebase` MUST NOT be suggested
    # (only `--delete` is compatible with --removed-from-remote).
    "git machete slide-out --removed-from-remote -":
        "--debug --delete -h --help -v --verbose",
    "git machete squash -":
        "--debug -f --fork-point -h --help -v --verbose",
    "git machete squash --fork-point ":
        "HEAD allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete squash --fork-point=":
        "HEAD allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete status -":
        "-L --color --debug -h --help -l --list-commits --list-commits-with-hashes "
        "--no-detect-squash-merges --squash-merge-detection -v --verbose",
    "git machete status --color ":
        "always auto never",
    "git machete status --color=":
        "always auto never",
    "git machete status --squash-merge-detection ":
        "exact none simple",
    "git machete status --squash-merge-detection=":
        "exact none simple",
    "git machete t -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "-n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --no-push-untracked --push --push-untracked --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    "git machete t --return-to ":
        "HERE NEAREST-REMAINING STAY",
    "git machete t --return-to=":
        "HERE NEAREST-REMAINING STAY",
    "git machete t --start-from ":
        "FIRST-ROOT HERE ROOT allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete t --start-from=":
        "FIRST-ROOT HERE ROOT allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete traverse -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "-n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --no-push-untracked --push --push-untracked --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    "git machete traverse --return-to ":
        "HERE NEAREST-REMAINING STAY",
    "git machete traverse --return-to=":
        "HERE NEAREST-REMAINING STAY",
    "git machete traverse --squash-merge-detection ":
        "exact none simple",
    "git machete traverse --squash-merge-detection=":
        "exact none simple",
    "git machete traverse --start-from ":
        "FIRST-ROOT HERE ROOT allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete traverse --stop-after ":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    "git machete traverse --stop-after=":
        "allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    # Mutex: with --push on the cmdline, `--no-push` MUST NOT be suggested.
    "git machete traverse --push -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "-n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push-untracked --push-untracked --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with --no-push on the cmdline, `--push` MUST NOT be suggested.
    "git machete traverse --no-push -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "-n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push-untracked --push-untracked --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with --push-untracked on the cmdline,
    # `--no-push-untracked` MUST NOT be suggested.
    "git machete traverse --push-untracked -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "-n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --push --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with --no-push-untracked on the cmdline,
    # `--push-untracked` MUST NOT be suggested.
    "git machete traverse --no-push-untracked -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "-n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --push --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with -W (== --fetch + --whole) on the cmdline,
    # `-F`/`--fetch`, `-l`/`--list-commits`, `-w`/`--whole` MUST NOT be suggested.
    "git machete traverse -W -":
        "-H -L -M --debug -h --help --merge -n --no-detect-squash-merges "
        "--no-edit-merge --no-interactive-rebase --no-push --no-push-untracked "
        "--push --push-untracked --return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -y --yes",
    # Mutex: with -F (== --fetch) on the cmdline, `-W` MUST NOT be suggested
    # (since -W implies --fetch + --whole).
    "git machete traverse -F -":
        "-H -L -M --debug -h --help -l --list-commits --merge -n "
        "--no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --no-push-untracked --push --push-untracked "
        "--return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with -H (== --sync-github-prs) on the cmdline,
    # `-L`/`--sync-gitlab-mrs` MUST NOT be suggested.
    "git machete traverse -H -":
        "-F -M -W --debug --fetch -h --help -l --list-commits --merge -n "
        "--no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --no-push-untracked --push --push-untracked "
        "--return-to --squash-merge-detection --start-from --stop-after -v --verbose -w --whole -y --yes",
    # Mutex: with -M (== --merge) on the cmdline,
    # `--no-interactive-rebase` MUST NOT be suggested.
    "git machete traverse -M -":
        "-F -H -L -W --debug --fetch -h --help -l --list-commits -n "
        "--no-detect-squash-merges --no-edit-merge "
        "--no-push --no-push-untracked --push --push-untracked "
        "--return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with -n on the cmdline,
    # `--no-edit-merge`, `--no-interactive-rebase`, `-y`/`--yes` MUST NOT be suggested.
    "git machete traverse -n -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "--no-detect-squash-merges "
        "--no-push --no-push-untracked --push --push-untracked "
        "--return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole",
    # Mutex: with --no-interactive-rebase on the cmdline,
    # `-n` and `-M`/`--merge` MUST NOT be suggested.
    "git machete traverse --no-interactive-rebase -":
        "-F -H -L -W --debug --fetch -h --help -l --list-commits "
        "--no-detect-squash-merges --no-edit-merge "
        "--no-push --no-push-untracked --push --push-untracked "
        "--return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole -y --yes",
    # Mutex: with -y (== --yes) on the cmdline, `-n` MUST NOT be suggested
    # (since --yes implies -n).
    "git machete traverse -y -":
        "-F -H -L -M -W --debug --fetch -h --help -l --list-commits --merge "
        "--no-detect-squash-merges --no-edit-merge --no-interactive-rebase "
        "--no-push --no-push-untracked --push --push-untracked "
        "--return-to --squash-merge-detection --start-from --stop-after "
        "--sync-github-prs --sync-gitlab-mrs -v --verbose -w --whole",
    "git machete update -":
        "-M --debug -f --fork-point -h --help --merge -n --no-edit-merge --no-interactive-rebase -v --verbose",
    "git machete update -f ":
        "HEAD allow-ownership-link build-chain call-ws develop drop-constraint hotfix/add-trigger master",
    # Mutex: with -n on the cmdline,
    # `--no-edit-merge` and `--no-interactive-rebase` MUST NOT be suggested.
    "git machete update -n -":
        "-M --debug -f --fork-point -h --help --merge -v --verbose",
    "git machete version ":
        ""
}


@pytest.mark.completion_e2e
class TestCompletionEndToEnd:

    create_repo()

    @classmethod
    def setup_class(cls) -> None:
        # Branch names mirror `scripts/setup-sandbox` for consistency.
        # The actual commit/ancestry relationship between the branches is irrelevant for completion
        # (only the branch names and the layout file matter), so we don't reproduce the sandbox's exact history.
        new_branch("develop")
        commit()
        set_git_config_key("machete.overrideForkPoint.develop.to", get_current_commit_hash())
        commit()
        new_branch("allow-ownership-link")
        commit()
        new_branch("build-chain")
        commit()
        check_out("develop")
        new_branch("call-ws")
        commit()
        new_branch("drop-constraint")  # deliberately left out of the layout, so it stays unmanaged
        commit()
        new_branch("master")
        commit()
        new_branch("hotfix/add-trigger")
        commit()
        check_out("master")
        rewrite_branch_layout_file(
            "develop\n"
            "\tallow-ownership-link\n"
            "\t\tbuild-chain\n"
            "\tcall-ws\n"
            "master\n"
            "\thotfix/add-trigger\n"
        )

    def test_fish_version(self) -> None:
        raw = popen("fish --version")
        version_match = re.search(r"[0-9]+(\.[0-9]+)*", raw)
        assert version_match is not None
        version_raw = version_match.group(0)
        version = tuple(map(int, version_raw.split('.')))

        # Only fish 4.0.0 and 4.0.1 are known to break our completions; both
        # the 3.x line (which is what Ubuntu's default repos still ship, and
        # what `.circleci/config.yml` therefore picks up) and 4.0.2+ work
        # fine, so the assertion narrowly excludes just those two releases
        # rather than imposing a >= 4.0.2 floor that would also reject the
        # perfectly working 3.x.
        assert not (4, 0, 0) <= version < (4, 0, 2), \
            f"Fish 4.0.0 and 4.0.1 are known to break completions; install 3.x or >= 4.0.2 (is: {version_raw})"

    @pytest.mark.parametrize("input,expected_result", test_cases.items(), ids=lambda x: x if x.startswith('git machete') else '')
    @pytest.mark.parametrize("script_name", ["complete-bash.sh", "complete-fish.fish", "complete-zsh.zsh"])
    def test_completion(self, input: str, expected_result: str, script_name: str) -> None:
        script = pathlib.Path(__file__).parent.joinpath(script_name).absolute()
        output_tokens = popen(f"'{script}' '{input}'").split()
        result = " ".join(sorted(output_tokens, key=lambda s: ''.join([c for c in s if c.isalpha()])))
        assert result == expected_result, f"for '{input}'"
