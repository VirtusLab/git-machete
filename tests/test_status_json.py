# flake8: noqa: E501
import json

from pytest_mock import MockerFixture

from tests.base_test import BaseTest
from tests.cli_runner import assert_failure, assert_success, launch_command, rewrite_branch_layout_file
from tests.git_repository import check_out, commit, create_repo, create_repo_with_remote, detach_head, fetch, new_branch, push, reset_to
from tests.mockers import overridden_environment
from tests.shell import execute, set_file_executable, write_to_file

_minute = 0


def commit_on_fixed_date(message: str) -> None:
    """Every commit gets its own fixed date, so that commit hashes (which show up in the JSON) are the same on every run."""
    global _minute
    _minute += 1
    date = f"2018-08-20T20:{_minute:02d}:00+0200"
    with overridden_environment(GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date):
        commit(message)


def create_repo_with_all_edge_states() -> None:
    global _minute
    _minute = 0
    create_repo()
    new_branch("master")
    commit_on_fixed_date("master 1")
    new_branch("red")
    commit_on_fixed_date("red commit")
    check_out("master")
    commit_on_fixed_date("master 2")
    new_branch("merged")
    commit_on_fixed_date("merged commit")
    check_out("master")
    execute("git merge --ff-only merged")
    commit_on_fixed_date("master 3")
    new_branch("develop")
    commit_on_fixed_date("develop commit")
    check_out("master")
    new_branch("side")
    commit_on_fixed_date("side commit")
    new_branch("yellow")
    commit_on_fixed_date("yellow commit")
    check_out("master")
    new_branch("side-2")
    commit_on_fixed_date("side-2 commit")
    new_branch("overridden")
    commit_on_fixed_date("overridden commit")
    check_out("develop")

    body: str = \
        """
        master
            develop
            yellow
            overridden
            red
            merged
        """
    rewrite_branch_layout_file(body)
    launch_command("fork-point", "overridden", "--override-to-parent")


class TestStatusJson(BaseTest):

    def test_status_json_multi_root_tree_with_current_branch(self) -> None:
        global _minute
        _minute = 0
        create_repo()
        new_branch("master")
        commit_on_fixed_date("master commit")
        new_branch("develop")
        commit_on_fixed_date("develop commit")
        new_branch("feature")
        commit_on_fixed_date("feature commit")
        check_out("master")
        new_branch("hotfix")
        commit_on_fixed_date("hotfix commit")
        check_out("master")
        new_branch("release")
        commit_on_fixed_date("release commit")
        check_out("feature")

        body: str = \
            """
            master
                develop
                    feature
                hotfix
            release
            """
        rewrite_branch_layout_file(body)

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master",
                "release"
              ],
              "head": {
                "branch": "feature",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop",
                    "hotfix"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [
                    "feature"
                  ],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "feature",
                  "parent": "develop",
                  "children": [],
                  "is_current": true,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "ac4b2834959d087d4cff5404e425bd323421a36c",
                    "overridden": false,
                    "inferred_from": [
                      "develop"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "hotfix",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "release",
                  "parent": null,
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)

    def test_status_json_every_sync_to_parent_state(self) -> None:
        create_repo_with_all_edge_states()

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": "develop",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop",
                    "yellow",
                    "overridden",
                    "red",
                    "merged"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [],
                  "is_current": true,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "76a55ae8586d8deac5fe57fcf00318c3fd843dcb",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "yellow",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync_but_fork_point_off",
                  "fork_point": {
                    "hash": "17041a5b85c6d556676c2b737f18901abc02daa6",
                    "overridden": false,
                    "inferred_from": [
                      "side"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "overridden",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "76a55ae8586d8deac5fe57fcf00318c3fd843dcb",
                    "overridden": true,
                    "inferred_from": []
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "red",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "out_of_sync",
                  "fork_point": {
                    "hash": "beb224ec1bb6642fe7e2fd12be1648d171bdd1a9",
                    "overridden": false,
                    "inferred_from": []
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "merged",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "merged",
                  "fork_point": {
                    "hash": "5f522fea6c86e673fb7408c47665995953f4bf2a",
                    "overridden": false,
                    "inferred_from": []
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)

    def test_status_json_every_sync_to_remote_state(self) -> None:
        global _minute
        _minute = 0
        create_repo_with_remote()
        new_branch("master")
        commit_on_fixed_date("master commit")
        push()
        new_branch("untracked")
        commit_on_fixed_date("untracked commit")
        check_out("master")
        new_branch("ahead")
        commit_on_fixed_date("ahead commit 1")
        push()
        commit_on_fixed_date("ahead commit 2")
        check_out("master")
        new_branch("behind")
        commit_on_fixed_date("behind commit 1")
        push()
        commit_on_fixed_date("behind commit 2")
        push()
        reset_to("HEAD~")
        check_out("master")
        new_branch("diverged-newer")
        commit_on_fixed_date("diverged-newer base")
        push()
        execute("git branch temp-remote-side")
        check_out("temp-remote-side")
        commit_on_fixed_date("diverged-newer remote commit")
        push(tracking_branch="diverged-newer", set_upstream=False)
        check_out("diverged-newer")
        commit_on_fixed_date("diverged-newer local commit")
        check_out("master")
        new_branch("diverged-older")
        commit_on_fixed_date("diverged-older base")
        push()
        commit_on_fixed_date("diverged-older local commit")
        execute("git branch temp-remote-side-2 diverged-older~")
        check_out("temp-remote-side-2")
        commit_on_fixed_date("diverged-older remote commit")
        push(tracking_branch="diverged-older", set_upstream=False)
        fetch()
        check_out("master")
        execute("git branch -D temp-remote-side temp-remote-side-2")

        body: str = \
            """
            master
                untracked
                ahead
                behind
                diverged-newer
                diverged-older
            """
        rewrite_branch_layout_file(body)

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": "master",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "untracked",
                    "ahead",
                    "behind",
                    "diverged-newer",
                    "diverged-older"
                  ],
                  "is_current": true,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "in_sync",
                    "remote": "origin"
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "untracked",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "untracked",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "ahead",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "ahead",
                    "remote": "origin"
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "behind",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "behind",
                    "remote": "origin"
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "diverged-newer",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "diverged_and_newer",
                    "remote": "origin"
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "diverged-older",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "diverged_and_older",
                    "remote": "origin"
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)

    def test_status_json_annotations_and_qualifiers(self) -> None:
        global _minute
        _minute = 0
        create_repo()
        new_branch("master")
        commit_on_fixed_date("master commit")
        for branch in ("develop", "feature", "docs", "plain"):
            check_out("master")
            new_branch(branch)
            commit_on_fixed_date(f"{branch} commit")

        body: str = \
            """
            master
                develop  PR #12 (alice) push=no
                feature  rebase=no slide-out=no update=merge
                docs  Zoë's "quoted" back\\slash
                plain
            """
        rewrite_branch_layout_file(body)

        expected = r"""
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": "plain",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop",
                    "feature",
                    "docs",
                    "plain"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "PR #12 (alice)",
                    "qualifiers": {
                      "rebase": true,
                      "push": false,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "feature",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": false,
                      "push": true,
                      "slide_out": false,
                      "update_merge": true
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "docs",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "Zo\u00eb's \"quoted\" back\\slash",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "plain",
                  "parent": "master",
                  "children": [],
                  "is_current": true,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)

    def test_status_json_list_commits(self) -> None:
        create_repo_with_all_edge_states()

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": "develop",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop",
                    "yellow",
                    "overridden",
                    "red",
                    "merged"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [],
                  "is_current": true,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "76a55ae8586d8deac5fe57fcf00318c3fd843dcb",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": [
                    {
                      "hash": "1232b14f448236a460e1bd317c257630455e4109",
                      "short_hash": "1232b14",
                      "subject": "develop commit",
                      "is_fork_point": false
                    }
                  ]
                },
                {
                  "name": "yellow",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync_but_fork_point_off",
                  "fork_point": {
                    "hash": "17041a5b85c6d556676c2b737f18901abc02daa6",
                    "overridden": false,
                    "inferred_from": [
                      "side"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": [
                    {
                      "hash": "17041a5b85c6d556676c2b737f18901abc02daa6",
                      "short_hash": "17041a5",
                      "subject": "side commit",
                      "is_fork_point": true
                    },
                    {
                      "hash": "8724e40580e80a020e911527929e43de473a71d4",
                      "short_hash": "8724e40",
                      "subject": "yellow commit",
                      "is_fork_point": false
                    }
                  ]
                },
                {
                  "name": "overridden",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "76a55ae8586d8deac5fe57fcf00318c3fd843dcb",
                    "overridden": true,
                    "inferred_from": []
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": [
                    {
                      "hash": "575cf0807dff46e28e627a44d15d96caaa5b8a28",
                      "short_hash": "575cf08",
                      "subject": "side-2 commit",
                      "is_fork_point": false
                    },
                    {
                      "hash": "b5836fb9150906d7ef1187b582c43733c29b6126",
                      "short_hash": "b5836fb",
                      "subject": "overridden commit",
                      "is_fork_point": false
                    }
                  ]
                },
                {
                  "name": "red",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "out_of_sync",
                  "fork_point": {
                    "hash": "beb224ec1bb6642fe7e2fd12be1648d171bdd1a9",
                    "overridden": false,
                    "inferred_from": []
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": [
                    {
                      "hash": "b58306b58e225788026ddccb923f359f8c2e53b1",
                      "short_hash": "b58306b",
                      "subject": "red commit",
                      "is_fork_point": false
                    }
                  ]
                },
                {
                  "name": "merged",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "merged",
                  "fork_point": {
                    "hash": "5f522fea6c86e673fb7408c47665995953f4bf2a",
                    "overridden": false,
                    "inferred_from": []
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": []
                }
              ]
            }
            """
        assert_success(["status", "--json", "-l"], expected)
        assert_success(["status", "--json", "-L"], expected)
        assert_success(["status", "--json", "--list-commits-with-hashes"], expected)

    def test_status_json_hook_output_and_color_is_ignored(self) -> None:
        global _minute
        _minute = 0
        create_repo()
        new_branch("master")
        commit_on_fixed_date("master commit")
        new_branch("develop")
        commit_on_fixed_date("develop commit")
        rewrite_branch_layout_file("master\n    develop\n")
        write_to_file(".git/hooks/machete-status-branch", "#!/bin/sh\nif [ \"$1\" = develop ]; then exit 1; fi\necho \"ascii-only=$ASCII_ONLY\"")
        set_file_executable(".git/hooks/machete-status-branch")

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": "develop",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": "ascii-only=true",
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [],
                  "is_current": true,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)
        assert_success(["status", "--json", "--color=always"], expected)

    def test_status_json_detached_head(self) -> None:
        global _minute
        _minute = 0
        create_repo()
        new_branch("master")
        commit_on_fixed_date("master commit")
        new_branch("develop")
        commit_on_fixed_date("develop commit")
        rewrite_branch_layout_file("master\n    develop\n")
        detach_head()

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": null,
                "detached": true
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)

    def test_status_json_during_rebase(self) -> None:
        global _minute
        _minute = 0
        create_repo()
        new_branch("master")
        commit_on_fixed_date("master commit")
        new_branch("develop")
        commit_on_fixed_date("develop commit")
        rewrite_branch_layout_file("master\n    develop\n")

        with overridden_environment(GIT_SEQUENCE_EDITOR="sed -i.bak '1s/^pick /edit /'"):
            launch_command("update")

        expected = """
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": null,
                "detached": true
              },
              "ongoing_operation": {
                "rebasing_branch": "develop",
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [
                    "develop"
                  ],
                  "is_current": false,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                },
                {
                  "name": "develop",
                  "parent": "master",
                  "children": [],
                  "is_current": false,
                  "sync_to_parent": "in_sync",
                  "fork_point": {
                    "hash": "78b082ad13421a1176fcbc526ea0791195890b2d",
                    "overridden": false,
                    "inferred_from": [
                      "master"
                    ]
                  },
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json"], expected)

    def test_status_json_empty_layout(self) -> None:
        create_repo()
        new_branch("master")
        commit()
        rewrite_branch_layout_file("")

        expected_error_message = """No branches listed in .git/machete. Consider one of:
* git machete discover
* git machete edit or edit .git/machete manually
* git machete github checkout-prs --mine
* git machete gitlab checkout-mrs --mine"""
        assert_failure(["status", "--json"], expected_error_message)

    def test_status_json_prunes_missing_branches_without_prompting(self, mocker: MockerFixture) -> None:
        global _minute
        _minute = 0
        self.patch_symbol(mocker, "git_machete.utils.terminal.is_stdout_a_tty", lambda: True)
        self.patch_symbol(mocker, "git_machete.utils.terminal.is_stderr_a_tty", lambda: True)
        create_repo()
        new_branch("master")
        commit_on_fixed_date("master commit")
        rewrite_branch_layout_file("master\n    foo\n")

        expected = """
            Warning: sliding invalid branch foo out of the branch layout file
            {
              "schema_version": 1,
              "squash_merge_detection": "simple",
              "roots": [
                "master"
              ],
              "head": {
                "branch": "master",
                "detached": false
              },
              "ongoing_operation": {
                "rebasing_branch": null,
                "bisecting_branch": null,
                "am": false,
                "cherry_pick": false,
                "merge": false,
                "revert": false
              },
              "branches": [
                {
                  "name": "master",
                  "parent": null,
                  "children": [],
                  "is_current": true,
                  "sync_to_parent": null,
                  "fork_point": null,
                  "sync_to_remote": {
                    "status": "no_remotes",
                    "remote": null
                  },
                  "annotation": {
                    "text": "",
                    "qualifiers": {
                      "rebase": true,
                      "push": true,
                      "slide_out": true,
                      "update_merge": false
                    }
                  },
                  "hook_output": null,
                  "commits": null
                }
              ]
            }
            """
        assert_success(["status", "--json", "--color=never"], expected)
        assert_success(["list", "managed"], "master\n")

    def test_status_json_agrees_with_text_output(self) -> None:
        create_repo_with_all_edge_states()

        junction_to_state = {"o": "in_sync", "?": "in_sync_but_fork_point_off", "x": "out_of_sync", "m": "merged"}
        states_from_text = {}
        for line in launch_command("status", "--color=never").splitlines():
            stripped = line.strip(" |*")
            if len(stripped) > 2 and stripped[0] in junction_to_state and stripped[1] == "-":
                states_from_text[stripped[2:].split()[0]] = junction_to_state[stripped[0]]

        document = json.loads(launch_command("status", "--json"))
        states_from_json = {b["name"]: b["sync_to_parent"] for b in document["branches"] if b["parent"] is not None}
        assert states_from_text == states_from_json
        assert sorted(states_from_json.values()) == sorted(list(junction_to_state.values()) + ["in_sync"])
