from typing import List

from git_machete.generated_docs import long_docs
from git_machete.help import alias_by_command, command_groups, commands_and_aliases
from git_machete.utils.exceptions import ExitCode
from tests.base_test import BaseTest
from tests.cli_runner import launch_command, launch_command_capturing_output_and_exception
from tests.git_repository import create_repo, set_git_config_key


class TestHelp(BaseTest):

    def test_help(self) -> None:
        output, e = launch_command_capturing_output_and_exception()
        assert output and "Quick start tip" in output
        assert type(e) is SystemExit
        assert e.code == ExitCode.ARGUMENT_ERROR

        assert "--verbose" in launch_command("help")

        output, e = launch_command_capturing_output_and_exception("help", "no-such-command")
        assert type(e) is SystemExit
        assert e.code == ExitCode.ARGUMENT_ERROR

        help_topics: List[str] = ['config', 'format', 'hooks']

        for command in commands_and_aliases:

            launch_command("help", command)

            if command not in help_topics:
                output, e = launch_command_capturing_output_and_exception(command, "--help")
                assert output is not None
                assert "Usage" in output
                assert type(e) is SystemExit
                assert e.code == ExitCode.SUCCESS
            else:
                output, e = launch_command_capturing_output_and_exception(command, "--help")
                assert type(e) is SystemExit
                assert e.code == ExitCode.ARGUMENT_ERROR

    def test_merge_help_explains_stacked_branch_tradeoff(self) -> None:
        for command in ("slide-out", "traverse", "update"):
            output = launch_command("help", command)
            assert "For stacked branches, rebase is recommended because merges can create tangled history." in output
            assert "https://github.com/VirtusLab/git-machete#can-i-use-git-merge-for-syncing-stacked-branches" in output

    def test_help_output_has_no_ansi_codes(self) -> None:
        for command in commands_and_aliases:
            help_output = launch_command('help', command)
            assert '\033' not in help_output

    def test_aliases_unique(self) -> None:
        assert len(alias_by_command.values()) == len(set(alias_by_command.values()))

    def test_all_commands_present_in_command_groups(self) -> None:
        # Deprecated commands are intentionally excluded from the help overview.
        intentionally_hidden = {'clean'}
        grouped = {cmd for _, cmds in command_groups for cmd in cmds}
        for cmd in long_docs:
            if cmd not in intentionally_hidden:
                assert cmd in grouped, f"`{cmd}` is in long_docs but missing from command_groups in cli.py"

    def test_help_succeeds_despite_invalid_git_config_key(self) -> None:
        create_repo()
        set_git_config_key("machete.squashMergeDetection", "invalid")
        help_output = launch_command('help')
        assert "Usage:" in help_output
