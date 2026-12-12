import os
from pathlib import Path
from tempfile import mkdtemp

import pytest

from git_machete.git_version_thresholds import WORKTREE_COMMAND
from git_machete.utils.exceptions import UnderlyingGitException
from tests.base_test import BaseTest
from tests.cli_runner import assert_failure, launch_command
from tests.git_repository import commit, create_repo, get_git_version, new_branch, set_git_config_key
from tests.shell import execute


class TestFile(BaseTest):

    def test_file(self) -> None:
        """
        Verify behavior of a 'git machete file' command.
        """

        create_repo()
        new_branch("master")
        commit("master commit.")
        new_branch("develop")
        commit("develop commit.")
        new_branch("feature")
        commit("feature commit.")

        # check branch layout file path when inside a normal directory
        branch_layout_file_full_path = launch_command("file")
        branch_layout_file_path = Path(branch_layout_file_full_path).parts
        branch_layout_file_path_relative_to_git_dir = '/'.join(branch_layout_file_path[-2:]).rstrip('\n')
        assert branch_layout_file_path_relative_to_git_dir == '.git/machete'

        if get_git_version() >= WORKTREE_COMMAND:  # `git worktree` command was introduced in git version 2.5
            # check branch layout file path when inside a worktree using the default `True` value
            # for the `machete.worktree.useTopLevelMacheteFile` key
            execute("git worktree add -f -b snickers_feature snickers_worktree develop")
            os.chdir('snickers_worktree')
            branch_layout_file_full_path = launch_command("file")
            branch_layout_file_path = Path(branch_layout_file_full_path).parts
            branch_layout_file_path_relative_to_git_dir = '/'.join(branch_layout_file_path[-2:]).rstrip('\n')
            assert branch_layout_file_path_relative_to_git_dir == '.git/machete'

            # check branch layout file path when inside a worktree
            # but with the `machete.worktree.useTopLevelMacheteFile` key set to `False`
            set_git_config_key('machete.worktree.useTopLevelMacheteFile', 'false')
            execute("git worktree add -f -b mars_feature mars_worktree develop")
            os.chdir('mars_worktree')
            branch_layout_file_full_path = launch_command("file")
            branch_layout_file_path = Path(branch_layout_file_full_path).parts
            branch_layout_file_path_relative_to_git_dir = '/'.join(branch_layout_file_path[-4:]).rstrip('\n')
            assert branch_layout_file_path_relative_to_git_dir == '.git/worktrees/mars_worktree/machete'

    @pytest.mark.skipif(get_git_version() < WORKTREE_COMMAND, reason="git worktree requires git 2.5")
    def test_file_in_worktree_with_separate_git_dir(self) -> None:
        os.chdir(mkdtemp())
        execute("git init --separate-git-dir=metadata main")
        os.chdir("main")
        set_git_config_key("user.email", "tester@test.com")
        set_git_config_key("user.name", "Tester Test")
        set_git_config_key("commit.gpgsign", "false")
        new_branch("master")
        execute("git commit --allow-empty -m init")
        execute("git worktree add -b feature ../linked")
        layout = Path("..", "metadata", "machete").resolve()
        os.chdir("../linked")

        assert Path(launch_command("file").rstrip("\n")) == layout

    @pytest.mark.skipif(get_git_version() < WORKTREE_COMMAND, reason="git worktree requires git 2.5")
    def test_file_in_worktree_of_bare_repo(self) -> None:
        os.chdir(mkdtemp())
        create_repo()
        new_branch("master")
        commit("Initial commit")
        bare = Path("..", "bare.git").resolve()
        linked = Path("..", "linked").resolve()
        execute(f'git clone --bare . "{bare}"')
        execute(f'git --git-dir="{bare}" worktree add -b feature "{linked}" master')
        os.chdir(linked)

        assert Path(launch_command("file").rstrip("\n")) == bare / "machete"

    def test_file_outside_git_repo(self) -> None:
        os.chdir(mkdtemp())
        assert_failure(["file", "--debug"], "Not a git repository", expected_type=UnderlyingGitException)

    def test_file_when_git_machete_is_a_directory(self) -> None:
        create_repo()
        execute(f"mkdir .git{os.path.sep}machete")
        assert_failure(["file"], ".git/machete is a directory rather than a regular file, aborting")
