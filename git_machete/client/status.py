"""Status command: display branch tree and sync state."""

import io
import json
import os
import sys
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from git_machete.annotation import Annotation, Qualifiers
from git_machete.client.base import MacheteClient, SyncToParentStatus
from git_machete.client.state import ManagedBranchName
from git_machete.config import SquashMergeDetection
from git_machete.git import BranchPair, FullCommitHash, GitLogEntry, LocalBranchShortName, SyncToRemoteStatus
from git_machete.utils import markup
from git_machete.utils._subproc import PopenResult
from git_machete.utils.cmd import popen_cmd
from git_machete.utils.debug_log import debug
from git_machete.utils.exceptions import MacheteException
from git_machete.utils.markup import escape_markup, print_fmt, warn
from git_machete.utils.paths import Path, strip_longest_common_path_prefix

STATUS_JSON_SCHEMA_VERSION = 1


class StatusFlags(NamedTuple):
    """Options and display flags for status output."""

    maybe_space_before_branch_name: str
    opt_list_commits: bool
    opt_list_commits_with_hashes: bool
    opt_squash_merge_detection: SquashMergeDetection
    # Fork points are otherwise only computed for `--list-commits`; the JSON output reports them for every non-root branch.
    opt_include_fork_points: bool = False


class StatusOngoingOperation(NamedTuple):
    """Which branch (if any) is checked out / rebased / bisected and which Git operations are in progress."""

    currently_bisected_branch: Optional[LocalBranchShortName]
    currently_rebased_branch: Optional[LocalBranchShortName]
    currently_checked_out_branch: Optional[LocalBranchShortName]
    is_am_in_progress: bool
    is_cherry_pick_in_progress: bool
    is_merge_in_progress: bool
    is_revert_in_progress: bool


class StatusForkPoint(NamedTuple):
    """Fork point of a non-root branch, as used for classifying its edge to the parent."""

    hash: FullCommitHash
    # An override is configured for the branch and was used instead of inferring the fork point from reflogs.
    overridden: bool
    # Local or remote branches whose unique history the fork point seems to belong to (empty when overridden); in no particular order.
    inferred_from: List[str]


class StatusCommit(NamedTuple):
    """A commit listed under a branch with `--list-commits`."""

    entry: GitLogEntry
    is_fork_point: bool


class StatusBranch(NamedTuple):
    """Per-branch data for status output (tree structure, sync state, commits, annotations)."""

    parent: Optional[ManagedBranchName]
    children: List[ManagedBranchName]
    sync_to_parent_status: SyncToParentStatus
    # `None` unless computed (see `StatusFlags.opt_list_commits` and `opt_include_fork_points`), or when no fork point can be determined.
    fork_point: Optional[StatusForkPoint]
    commits: List[StatusCommit]
    sync_to_remote_status: SyncToRemoteStatus
    # `None` for `NO_REMOTES` and `UNTRACKED`.
    remote: Optional[str]
    # Single-line, unescaped output of the `machete-status-branch` hook; `None` if the hook did not run or failed.
    hook_output: Optional[str]
    annotation: Optional[Annotation]
    worktree_label: Optional[str]


class StatusData(NamedTuple):
    """All precomputed data needed to render status output (tree and optional warning)."""

    flags: StatusFlags
    # Keep the dict keyed on the broader `LocalBranchShortName` to spare every downstream helper from `ManagedBranchName`-narrowing dance
    # when indexing via a parent/sibling-of-ancestor (which mypy tracks as the broader type).
    branches: Dict[LocalBranchShortName, StatusBranch]
    branches_in_display_order: List[ManagedBranchName]
    roots: List[ManagedBranchName]
    ongoing_operation: StatusOngoingOperation


class StatusFormatOutput(NamedTuple):
    """Result of formatting status output. Returned by format_status_output."""

    result: str
    # Maps each branch to the 0-based index of the line in result (when split by newlines) where it appears.
    line_for_branch: Dict[LocalBranchShortName, int]


class StatusMacheteClient(MacheteClient):
    """Client for the status command. Exposes status() and can be used as a mixin for other clients."""

    @staticmethod
    def format_status_output(
        data: StatusData,
        *,
        selected_branch: Optional[LocalBranchShortName] = None,
    ) -> StatusFormatOutput:
        """Pure function: given StatusData, returns StatusFormatOutput (result string and line_for_branch).
        When selected_branch is set, that branch's name (not annotation/sync status) is wrapped in reverse video.
        line_for_branch maps each branch to the 0-based line index in result where it appears."""

        edge_color_tag: Dict[SyncToParentStatus, str] = {
            SyncToParentStatus.IN_SYNC: "green",
            SyncToParentStatus.IN_SYNC_BUT_FORK_POINT_OFF: "yellow",
            SyncToParentStatus.OUT_OF_SYNC: "red",
            SyncToParentStatus.MERGED_TO_PARENT: "dim"
        }
        edge_junction_char: Dict[SyncToParentStatus, str] = {
            SyncToParentStatus.IN_SYNC: "o",
            SyncToParentStatus.IN_SYNC_BUT_FORK_POINT_OFF: "?",
            SyncToParentStatus.OUT_OF_SYNC: "x",
            SyncToParentStatus.MERGED_TO_PARENT: "m"
        }
        out = io.StringIO()
        space = data.flags.maybe_space_before_branch_name
        line_for_branch: Dict[LocalBranchShortName, int] = {}
        line_index = 0

        next_sibling_of_ancestor_by_branch: Dict[LocalBranchShortName, List[Optional[LocalBranchShortName]]] = {}

        def prefix_dfs(parent: LocalBranchShortName, accumulated_path: List[Optional[LocalBranchShortName]]) -> None:
            next_sibling_of_ancestor_by_branch[parent] = accumulated_path
            children = data.branches[parent].children
            if children:
                shifted_children: List[Optional[LocalBranchShortName]] = children[1:]  # type: ignore[assignment]
                for (v, nv) in zip(children, shifted_children + [None]):
                    prefix_dfs(v, accumulated_path + [nv])

        for root in data.roots:
            prefix_dfs(root, accumulated_path=[])

        def write_line_prefix(
            for_branch: LocalBranchShortName,
            next_sibling_of_ancestor: List[Optional[LocalBranchShortName]],
            suffix: str,
        ) -> None:

            out.write("  " + space)
            for sibling in next_sibling_of_ancestor[:-1]:
                if not sibling:
                    out.write("  " + space)
                else:
                    tag = edge_color_tag[data.branches[sibling].sync_to_parent_status]
                    out.write(f"<{tag}><vbar/> {space}</{tag}>")
            tag = edge_color_tag[data.branches[for_branch].sync_to_parent_status]
            out.write(f"<{tag}>{suffix}</{tag}>")

        for branch in data.branches_in_display_order:
            b = data.branches[branch]
            next_sibling_of_ancestor = next_sibling_of_ancestor_by_branch[branch]
            if b.parent is not None:
                write_line_prefix(branch, next_sibling_of_ancestor, "<vbar/>")
                out.write("\n")
                line_index += 1
                for status_commit in b.commits:
                    commit = status_commit.entry
                    fp_suffix = StatusMacheteClient._fork_point_suffix(data.flags, b, commit) if status_commit.is_fork_point else ''
                    write_line_prefix(branch, next_sibling_of_ancestor, "<vbar/>")
                    subj = escape_markup(commit.subject)
                    out.write(
                        f' {f"<dim>{commit.short_hash}</dim>  " if data.flags.opt_list_commits_with_hashes else ""}'
                        f'<dim>{subj}</dim>{fp_suffix}\n'
                    )
                    line_index += 1
                junc_char = edge_junction_char[b.sync_to_parent_status]
                next_sibling_of_branch: Optional[LocalBranchShortName] = next_sibling_of_ancestor[-1]
                if next_sibling_of_branch and data.branches[next_sibling_of_branch].sync_to_parent_status == b.sync_to_parent_status:
                    unicode_junc = "├─"
                else:
                    unicode_junc = "└─"
                junction = f"<ifansi>{unicode_junc}<else>{junc_char}-</ifansi>"
                write_line_prefix(branch, next_sibling_of_ancestor, junction + space)
            else:
                if branch != data.roots[0]:
                    out.write("\n")
                    line_index += 1
                out.write("  " + space)

            line_for_branch[branch] = line_index
            op = data.ongoing_operation
            if branch in (op.currently_checked_out_branch, op.currently_rebased_branch, op.currently_bisected_branch):
                if branch == op.currently_rebased_branch:
                    prefix = "REBASING "
                elif branch == op.currently_bisected_branch:
                    prefix = "BISECTING "
                elif op.is_am_in_progress:
                    prefix = "GIT AM IN PROGRESS "
                elif op.is_cherry_pick_in_progress:
                    prefix = "CHERRY-PICKING "
                elif op.is_merge_in_progress:
                    prefix = "MERGING "
                elif op.is_revert_in_progress:
                    prefix = "REVERTING "
                else:
                    prefix = ""
                if prefix:
                    current = f"<b><red>{prefix}</red></b><b><u>{branch}</u><ifansi><else> *</ifansi></b>"
                else:
                    current = f"<b><u>{branch}</u><ifansi><else> *</ifansi></b>"
            else:
                current = f"<b>{branch}</b>"

            anno = ''
            if b.annotation is not None and b.annotation.formatted_full_text:
                anno = '  ' + b.annotation.formatted_full_text

            worktree_part = ''
            if b.worktree_label is not None:
                worktree_part = f" <green>[{escape_markup(b.worktree_label)}]</green>"

            if selected_branch is not None and branch == selected_branch:
                current_part = f"<reverse>{current}</reverse>"
            else:
                current_part = current
            sync_status = StatusMacheteClient._sync_to_remote_suffix(b.sync_to_remote_status, b.remote)
            hook_output = "" if b.hook_output is None else "  " + escape_markup(b.hook_output)
            out.write(f"{current_part}{anno}{worktree_part}{sync_status}{hook_output}\n")
            line_index += 1

        return StatusFormatOutput(result=out.getvalue(), line_for_branch=line_for_branch)

    @staticmethod
    def serialize_status_data(data: StatusData) -> str:
        """Pure function: given StatusData, returns the JSON document printed by `status --json`.
        The enum strings below are a public contract (see `docs/source/cli/status.rst`),
        hence the explicit mappings rather than `Enum.name`."""

        sync_to_parent_name: Dict[SyncToParentStatus, str] = {
            SyncToParentStatus.IN_SYNC: "in_sync",
            SyncToParentStatus.IN_SYNC_BUT_FORK_POINT_OFF: "in_sync_but_fork_point_off",
            SyncToParentStatus.OUT_OF_SYNC: "out_of_sync",
            SyncToParentStatus.MERGED_TO_PARENT: "merged",
        }
        sync_to_remote_name: Dict[SyncToRemoteStatus, str] = {
            SyncToRemoteStatus.NO_REMOTES: "no_remotes",
            SyncToRemoteStatus.UNTRACKED: "untracked",
            SyncToRemoteStatus.IN_SYNC_WITH_REMOTE: "in_sync",
            SyncToRemoteStatus.BEHIND_REMOTE: "behind",
            SyncToRemoteStatus.AHEAD_OF_REMOTE: "ahead",
            SyncToRemoteStatus.DIVERGED_FROM_AND_OLDER_THAN_REMOTE: "diverged_and_older",
            SyncToRemoteStatus.DIVERGED_FROM_AND_NEWER_THAN_REMOTE: "diverged_and_newer",
        }
        squash_merge_detection_name: Dict[SquashMergeDetection, str] = {
            SquashMergeDetection.NONE: "none",
            SquashMergeDetection.SIMPLE: "simple",
            SquashMergeDetection.EXACT: "exact",
        }

        op = data.ongoing_operation
        head_branch = op.currently_checked_out_branch

        branches: List[Dict[str, Any]] = []
        for name in data.branches_in_display_order:
            b = data.branches[name]
            annotation = b.annotation if b.annotation is not None else Annotation("", Qualifiers())
            fork_point: Optional[Dict[str, Any]] = None
            if b.fork_point is not None:
                fork_point = {
                    "hash": str(b.fork_point.hash),
                    "overridden": b.fork_point.overridden,
                    "inferred_from": sorted(b.fork_point.inferred_from),
                }
            commits: Optional[List[Dict[str, Any]]] = None
            if data.flags.opt_list_commits and b.parent is not None:
                commits = [
                    {
                        "hash": str(c.entry.hash),
                        "short_hash": str(c.entry.short_hash),
                        "subject": c.entry.subject,
                        "is_fork_point": c.is_fork_point,
                    }
                    for c in b.commits
                ]
            branches.append({
                "name": str(name),
                "parent": None if b.parent is None else str(b.parent),
                "children": [str(child) for child in b.children],
                "is_current": name == head_branch,
                "sync_to_parent": None if b.parent is None else sync_to_parent_name[b.sync_to_parent_status],
                "fork_point": fork_point,
                "sync_to_remote": {"status": sync_to_remote_name[b.sync_to_remote_status], "remote": b.remote},
                "annotation": {
                    "text": annotation.text_without_qualifiers,
                    "qualifiers": {
                        "rebase": annotation.qualifiers.rebase,
                        "push": annotation.qualifiers.push,
                        "slide_out": annotation.qualifiers.slide_out,
                        "update_merge": annotation.qualifiers.update_with_merge,
                    },
                },
                "hook_output": b.hook_output or None,
                "commits": commits,
            })

        document: Dict[str, Any] = {
            "schema_version": STATUS_JSON_SCHEMA_VERSION,
            "squash_merge_detection": squash_merge_detection_name[data.flags.opt_squash_merge_detection],
            "roots": [str(root) for root in data.roots],
            "head": {"branch": None if head_branch is None else str(head_branch), "detached": head_branch is None},
            "ongoing_operation": {
                "rebasing_branch": None if op.currently_rebased_branch is None else str(op.currently_rebased_branch),
                "bisecting_branch": None if op.currently_bisected_branch is None else str(op.currently_bisected_branch),
                "am": op.is_am_in_progress,
                "cherry_pick": op.is_cherry_pick_in_progress,
                "merge": op.is_merge_in_progress,
                "revert": op.is_revert_in_progress,
            },
            "branches": branches,
        }
        return json.dumps(document, indent=2, ensure_ascii=True)

    @staticmethod
    def _sync_to_remote_suffix(status: SyncToRemoteStatus, remote: Optional[str]) -> str:
        return {
            SyncToRemoteStatus.NO_REMOTES: "",
            SyncToRemoteStatus.UNTRACKED: "<orange> (untracked)</orange>",
            SyncToRemoteStatus.IN_SYNC_WITH_REMOTE: "",
            SyncToRemoteStatus.BEHIND_REMOTE: f"<red> (behind <b>{remote}</b>)</red>",
            SyncToRemoteStatus.AHEAD_OF_REMOTE: f"<red> (ahead of <b>{remote}</b>)</red>",
            SyncToRemoteStatus.DIVERGED_FROM_AND_OLDER_THAN_REMOTE: f"<red> (diverged from & older than <b>{remote}</b>)</red>",
            SyncToRemoteStatus.DIVERGED_FROM_AND_NEWER_THAN_REMOTE: f"<red> (diverged from <b>{remote}</b>)</red>",
        }[status]

    @staticmethod
    def _fork_point_suffix(flags: StatusFlags, b: StatusBranch, commit: GitLogEntry) -> str:
        """Markup shown after the commit that is the fork point of a green or yellow edge."""
        assert b.fork_point is not None
        is_fork_point_off = b.sync_to_parent_status == SyncToParentStatus.IN_SYNC_BUT_FORK_POINT_OFF
        marker = '<red><rarrow/> fork point ???</red>' if is_fork_point_off else '<red><rarrow/> fork point</red>'
        fp_branches_formatted = " and ".join(sorted(f"<u>{lb_or_rb}</u>" for lb_or_rb in b.fork_point.inferred_from))
        if fp_branches_formatted:
            # `???` already separates the marker from the prose; a colon would be redundant.
            separator = '' if is_fork_point_off else ':'
            commit_label = "this commit" if flags.opt_list_commits_with_hashes else f"commit {commit.short_hash}"
            return (
                f' {marker}{separator} {commit_label}'
                f' seems to be a part of the unique history of {fp_branches_formatted}'
            )
        # Reaching the green-edge marker with no inferring branches
        # means the fork point comes from an active override
        # (a fallback-to-parent fork point equals the parent hash, so it never appears in `parent..branch`).
        return f' {marker}: overridden'

    @staticmethod
    def _status_warning_message(data: StatusData) -> Optional[str]:
        """Derives the optional warning message for yellow edges (in-sync but fork point off)."""
        branches_in_sync_but_fork_point_off = [
            b for b in data.branches_in_display_order
            if data.branches[b].sync_to_parent_status == SyncToParentStatus.IN_SYNC_BUT_FORK_POINT_OFF
        ]
        if not branches_in_sync_but_fork_point_off:
            return None
        yellow_edge_branch = branches_in_sync_but_fork_point_off[0]
        if len(branches_in_sync_but_fork_point_off) == 1:
            first_part = (
                f"yellow edge indicates that fork point for <b>{yellow_edge_branch}</b> "
                f"is probably incorrectly inferred,\nor that some extra branch should be between "
                f"<b>{data.branches[yellow_edge_branch].parent}</b> and <b>{yellow_edge_branch}</b>"
            )
        else:
            affected_branches = ", ".join(f"<b>{b}</b>" for b in branches_in_sync_but_fork_point_off)
            first_part = (
                f"yellow edges indicate that fork points for {affected_branches} are probably incorrectly inferred,\n"
                "or that some extra branch should be added between each of these branches and its parent"
            )
        if not data.flags.opt_list_commits:
            second_part = (
                "Run `git machete status --list-commits` or "
                "`git machete status --list-commits-with-hashes` to see more details"
            )
        elif len(branches_in_sync_but_fork_point_off) == 1:
            second_part = (
                f"Consider using `git machete fork-point {yellow_edge_branch} --override-to-parent`,\n"
                f"rebasing <b>{yellow_edge_branch}</b> onto its parent with `git machete update`,\n"
                f"or reattaching <b>{yellow_edge_branch}</b> under a different parent branch"
            )
        else:
            second_part = (
                "Consider using `git machete fork-point <branch> --override-to-parent` for each affected branch,\n"
                "rebasing each branch onto its parent with `git machete update`,\n"
                "or reattaching the affected branches under different parent branches"
            )
        return f"{first_part}.\n\n{second_part}."

    def compute_status_data(self, *, flags: StatusFlags) -> StatusData:
        managed_branches: List[ManagedBranchName] = self._state.managed_branches  # already returns a copy

        sync_to_parent_status: Dict[LocalBranchShortName, SyncToParentStatus] = {}
        fork_point_hash_cached: Dict[LocalBranchShortName, Optional[FullCommitHash]] = {}
        fork_point_branches_cached: Dict[LocalBranchShortName, List[BranchPair]] = {}

        def fork_point_hash(for_branch: LocalBranchShortName) -> Optional[FullCommitHash]:
            if for_branch not in fork_point_hash_cached:
                try:
                    fork_point_hash_cached[for_branch], fork_point_branches_cached[for_branch] = \
                        self.fork_point_and_inferring_branch_pairs(for_branch, use_overrides=True)
                except MacheteException:
                    fork_point_hash_cached[for_branch], fork_point_branches_cached[for_branch] = None, []
            return fork_point_hash_cached[for_branch]

        for branch in managed_branches:
            parent_branch = self._state.get_parent(branch)
            if parent_branch is None:
                continue
            sync_to_parent_status[branch] = self.sync_to_parent_status(
                branch=branch,
                parent=parent_branch,
                opt_squash_merge_detection=flags.opt_squash_merge_detection)

        currently_bisected_branch = self._git.get_currently_bisected_branch_or_none()
        currently_rebased_branch = self._git.get_currently_rebased_branch_or_none()
        currently_checked_out_branch = self._git.get_currently_checked_out_branch_or_none()

        hook_path = self._git.get_hook_path("machete-status-branch")
        hook_executable = self._git.check_hook_executable(hook_path)

        fork_point_by_branch: Dict[LocalBranchShortName, StatusForkPoint] = {}
        if flags.opt_list_commits or flags.opt_include_fork_points:
            for branch in managed_branches:
                if not self._state.has_parent(branch):
                    continue
                fork_point = fork_point_hash(branch)
                if fork_point:
                    inferred_from = [str(lb_or_rb) for lb, lb_or_rb in fork_point_branches_cached[branch]]
                    fork_point_by_branch[branch] = StatusForkPoint(
                        hash=fork_point,
                        overridden=not inferred_from and self.has_any_fork_point_override_config(branch),
                        inferred_from=inferred_from)

        commits_by_branch: Dict[LocalBranchShortName, List[StatusCommit]] = {}
        if flags.opt_list_commits:
            for branch in managed_branches:
                if not self._state.has_parent(branch):
                    continue
                fork_point = fork_point_hash(branch)
                if not fork_point:
                    commits: List[StatusCommit] = []
                elif sync_to_parent_status[branch] == SyncToParentStatus.MERGED_TO_PARENT:
                    commits = []
                elif sync_to_parent_status[branch] == SyncToParentStatus.OUT_OF_SYNC:
                    # For red edges the branch has diverged from its parent: there is no clean linear
                    # `parent..branch` range. List only the commits unique to the branch
                    # (`fork_point..branch`, exclusive). The fork point itself is not shown, so no
                    # `-> fork point` marker is needed.
                    raw_commits = self._git.get_commits_between(fork_point, branch.full_name())
                    commits = [StatusCommit(commit, is_fork_point=False) for commit in raw_commits]
                else:
                    parent = self._state.get_parent(branch)
                    assert parent is not None
                    raw_commits = self._git.get_commits_between(parent.full_name(), branch.full_name())
                    commits = [StatusCommit(commit, is_fork_point=commit.hash == fork_point) for commit in raw_commits]
                commits_by_branch[branch] = commits

        sync_to_remote_by_branch: Dict[LocalBranchShortName, Tuple[SyncToRemoteStatus, Optional[str]]] = {}
        hook_output_by_branch: Dict[LocalBranchShortName, Optional[str]] = {}
        for branch in managed_branches:
            s, remote = self._git.get_combined_remote_sync_status(branch)
            sync_to_remote_by_branch[branch] = (SyncToRemoteStatus(s), remote)

            hook_output: Optional[str] = None
            if hook_executable:
                debug(f"running machete-status-branch hook ({hook_path}) for branch {branch}")
                hook_env = dict(os.environ, ASCII_ONLY=str(not markup.use_ansi_escapes_in_stdout).lower())
                status_code, stdout, stderr = self._popen_hook(
                    hook_path, branch, cwd=self._git.get_current_worktree_root_dir(), env=hook_env)
                if status_code == 0 and not stdout.isspace():
                    hook_output = stdout.replace('\n', ' ').rstrip()
                else:
                    debug(f"machete-status-branch hook ({hook_path}) for branch {branch} "
                          f"returned {status_code}; stdout: '{stdout}'; stderr: '{stderr}'")
            hook_output_by_branch[branch] = hook_output

        worktree_label_by_branch = self._compute_worktree_label_by_branch()

        branches: Dict[LocalBranchShortName, StatusBranch] = {}
        for branch in managed_branches:
            branches[branch] = StatusBranch(
                parent=self._state.get_parent(branch),
                children=self.children_of(branch) or [],
                sync_to_parent_status=sync_to_parent_status.get(branch, SyncToParentStatus.IN_SYNC),
                fork_point=fork_point_by_branch.get(branch),
                commits=commits_by_branch.get(branch, []),
                sync_to_remote_status=sync_to_remote_by_branch[branch][0],
                remote=sync_to_remote_by_branch[branch][1],
                hook_output=hook_output_by_branch[branch],
                annotation=self._state.get_annotation(branch),
                worktree_label=worktree_label_by_branch.get(branch),
            )

        return StatusData(
            flags=flags,
            branches=branches,
            branches_in_display_order=managed_branches,
            roots=self._state.roots,  # property returns a copy
            ongoing_operation=StatusOngoingOperation(
                currently_bisected_branch=currently_bisected_branch,
                currently_rebased_branch=currently_rebased_branch,
                currently_checked_out_branch=currently_checked_out_branch,
                is_am_in_progress=self._git.is_am_in_progress(),
                is_cherry_pick_in_progress=self._git.is_cherry_pick_in_progress(),
                is_merge_in_progress=self._git.is_merge_in_progress(),
                is_revert_in_progress=self._git.is_revert_in_progress(),
            ),
        )

    def status(
            self,
            *,
            warn_when_branch_in_sync_but_fork_point_off: bool,
            opt_list_commits: bool,
            opt_list_commits_with_hashes: bool,
            opt_squash_merge_detection: Optional[SquashMergeDetection],
            opt_json: bool = False
    ) -> None:
        # CLI flag > `machete.squashMergeDetection` config key > built-in `SIMPLE` default - see `CommandLineOptions`.
        if opt_squash_merge_detection is None:
            opt_squash_merge_detection = self._config.squash_merge_detection()
        maybe_space_before_branch_name = ' ' if self._config.status_extra_space_before_branch_name() else ''
        flags = StatusFlags(
            maybe_space_before_branch_name=maybe_space_before_branch_name,
            opt_list_commits=opt_list_commits,
            opt_list_commits_with_hashes=opt_list_commits_with_hashes,
            opt_squash_merge_detection=opt_squash_merge_detection,
            opt_include_fork_points=opt_json,
        )
        if opt_json:
            # The JSON document never contains escape sequences, so let the `machete-status-branch` hook know that as well.
            markup.use_ansi_escapes_in_stdout = False
            print(self.serialize_status_data(self.compute_status_data(flags=flags)))
            return
        data = self.compute_status_data(flags=flags)
        format_out = self.format_status_output(data)
        print_fmt(format_out.result, newline=False)
        if warn_when_branch_in_sync_but_fork_point_off:
            warning_msg = self._status_warning_message(data)
            if warning_msg is not None:
                print("", file=sys.stderr)
                warn(warning_msg)

    def _current_worktree_label(self) -> Optional[str]:
        """The literal label for the worktree that the *process* is standing in, or `None` to have that
        worktree named just like any other one. `<this worktree>` is only honest for commands that keep
        running in the directory they were launched from - `traverse`, which `chdir`s mid-run, overrides this."""
        return "<this worktree>"

    def _compute_worktree_label_by_branch(self) -> Dict[LocalBranchShortName, str]:
        """For each managed branch checked out in a worktree, derive a short label naming that worktree
        (rendered in `status` after the annotation).

        The labeling is uniform: *every* branch checked out in any worktree is labeled when the feature
        fires, so users see one consistent piece of info per branch rather than guessing why some
        branches carry a label and others don't. Concretely:

        * branch in the current worktree (whether main or linked) -> the literal returned by
          `_current_worktree_label` (`<this worktree>` by default) - self-explanatory so users encountering
          the label for the first time can interpret it without having to read any PSA in the status output,
        * branch in the main worktree, but the user is standing in a linked worktree -> `<main worktree>`,
        * branch in any other linked worktree -> that worktree's stripped-prefix label
          (`strip_longest_common_path_prefix` collapses sibling linked worktrees to plain basenames,
          so typical layouts like `~/worktrees/wt1`, `~/worktrees/wt2`, ... render as `wt1`, `wt2`, ...).

        Worktrees carrying a literal label stay out of the prefix computation, because mixing them in could
        artificially lengthen every remaining label (e.g. when the main worktree lives in the user's home dir
        but linked worktrees sit under `/tmp` - the only shared component would be `/`, leaving every label
        as a full absolute path).

        The whole feature is gated on at least one linked worktree existing: in a plain single-worktree
        repo we don't want a `[<this worktree>]` tag stuck on the current branch of every status output,
        since the user hasn't opted into the multi-worktree workflow and there's nothing to disambiguate.
        """
        branch_by_worktree_path = self._git.load_branch_by_worktree_root_dir()
        if not branch_by_worktree_path:
            return {}

        main_path = self._git.get_main_worktree_root_dir()
        current_path = self._git.get_current_worktree_root_dir()
        current_label = self._current_worktree_label()

        # `.keys()` covers detached-HEAD linked worktrees too - this is what makes the gate fire
        # in repos whose only linked worktree happens to be detached.
        linked_paths = sorted({p for p in branch_by_worktree_path.keys() if p != main_path})
        if not linked_paths:
            return {}

        paths_to_derive_label_for = [p for p in linked_paths if p != current_path or current_label is None]
        stripped = strip_longest_common_path_prefix([str(p) for p in paths_to_derive_label_for])
        label_by_linked_path = dict(zip(paths_to_derive_label_for, stripped))

        # For the same-branch-in-multiple-worktrees foot-gun, multiple iterations write to
        # `labels[branch]` - the last write wins. Since porcelain emits main first and linked
        # after (and `load_branch_by_worktree_root_dir` preserves insertion order), the linked
        # entry overwrites the main one - so the branch's label points at the linked worktree,
        # which is the surprising one of the two locations and the more useful one to surface.
        labels: Dict[LocalBranchShortName, str] = {}
        for path, branch in branch_by_worktree_path.items():
            if branch is None:
                continue
            if path == current_path and current_label is not None:
                labels[branch] = current_label
            elif path == main_path:
                labels[branch] = "<main worktree>"
            else:
                labels[branch] = label_by_linked_path[path]
        return labels

    @staticmethod
    def _popen_hook(*args: str, cwd: Path, env: Dict[str, str]) -> PopenResult:
        if sys.platform == "win32":
            return popen_cmd("sh", *args, cwd=cwd, env=env)
        else:
            return popen_cmd(*args, cwd=cwd, env=env)
