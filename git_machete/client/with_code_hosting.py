import itertools
import os
from typing import Dict, Iterator, List, Optional, Set, Tuple

from git_machete.annotation import Annotation, Qualifiers
from git_machete.client.state import ManagedBranchName
from git_machete.client.status import StatusMacheteClient
from git_machete.code_hosting import (CodeHostingApi, CodeHostingSpec, OrganizationAndRepository, OrganizationAndRepositoryAndRemote,
                                      PullRequest, is_matching_remote_url)
from git_machete.config import PRDescriptionIntroStyle, SquashMergeDetection
from git_machete.git import GitFormatPatterns, GitLogEntry, LocalBranchShortName, RemoteBranchShortName, SyncToRemoteStatus
from git_machete.utils import date
from git_machete.utils.collections import find_or_none, get_non_empty_lines
from git_machete.utils.debug_log import debug
from git_machete.utils.exceptions import InteractionStopped, MacheteException, UnexpectedMacheteException
from git_machete.utils.fs import slurp_file
from git_machete.utils.markup import colored_yes_no, green_ok, pretty_choices, print_fmt, warn
from git_machete.utils.paths import AbsPath


class MacheteClientWithCodeHosting(StatusMacheteClient):
    def __init__(self, spec: CodeHostingSpec, *, read_layout_file: bool = True,
                 verify_branches: bool = True,
                 interactively_slide_out_invalid_branches: bool = False):
        super().__init__(read_layout_file=read_layout_file,
                         verify_branches=verify_branches,
                         interactively_slide_out_invalid_branches=interactively_slide_out_invalid_branches)
        self.__code_hosting_spec: CodeHostingSpec = spec
        self.__code_hosting_client: Optional[CodeHostingApi] = None
        self.__all_open_prs: Optional[List[PullRequest]] = None
        self.__open_prs_by_author: Dict[str, List[PullRequest]] = {}

    @property
    def code_hosting_spec(self) -> CodeHostingSpec:
        return self.__code_hosting_spec

    @property
    def code_hosting_client(self) -> CodeHostingApi:
        if self.__code_hosting_client is None:
            raise UnexpectedMacheteException("Code hosting client has not been initialized, this is an unexpected state.")
        return self.__code_hosting_client

    @code_hosting_client.setter
    def code_hosting_client(self, value: CodeHostingApi) -> None:
        self.__code_hosting_client = value

    def _get_relevant_open_prs(self, author: Optional[str] = None) -> List[PullRequest]:
        # Honor `machete.{github,gitlab}.retrieveByAuthor`: download PRs by a single author rather than every open PR.
        # `author` is the `--by` login or the author of an explicit PR number; otherwise the current user.
        # Callers that need every open PR regardless of this key (e.g. the `--all` flag) call `_get_all_open_prs` directly instead;
        # once that has happened, reuse the already-downloaded full list here too (e.g. for reconstructing PR chains)
        # rather than issuing a second, narrower query.
        if self.__all_open_prs is not None:
            return self.__all_open_prs
        keys = self.code_hosting_spec.git_config_keys
        if self._config.code_hosting_retrieve_by_author(keys):
            if author is not None:
                return self._get_open_prs_by_author(author)
            return self._get_open_prs_of_current_user()
        return self._get_all_open_prs()

    def __in_org_repo_if_multiple_remotes(self) -> str:
        # With more than one remote (e.g. `origin` and `upstream` when working on a fork),
        # it's not obvious which repository the PRs/MRs are looked up in, so name it explicitly.
        if len(self._git.get_remotes()) > 1:
            return f' in <b>{self.code_hosting_client.organization}/{self.code_hosting_client.repository}</b>'
        return ''

    def _get_all_open_prs(self) -> List[PullRequest]:
        if self.__all_open_prs is None:
            spec = self.code_hosting_spec
            in_org_repo = self.__in_org_repo_if_multiple_remotes()
            print_fmt(f'Checking for open {spec.display_name} {spec.pr_short_name}s{in_org_repo}... ', newline=False)
            self.__all_open_prs = self.code_hosting_client.get_all_open_pull_requests()
            print_fmt(green_ok())
        return self.__all_open_prs

    def _get_open_prs_of_current_user(self) -> List[PullRequest]:
        spec = self.code_hosting_spec
        keys = spec.git_config_keys
        author = self.code_hosting_client.get_current_user_login()
        if author is None:
            raise MacheteException(
                f'`{keys.retrieve_by_author}` git config key is set, '
                f'but the current {spec.display_name} user could not be determined.\n'
                f'Provide a {spec.display_name} API token via one of the:{spec.token_providers_message}')
        return self._get_open_prs_by_author(author)

    def _get_open_prs_by_author(self, author: str) -> List[PullRequest]:
        if author not in self.__open_prs_by_author:
            spec = self.code_hosting_spec
            in_org_repo = self.__in_org_repo_if_multiple_remotes()
            print_fmt(f'Checking for open {spec.display_name} {spec.pr_short_name}s{in_org_repo} by {author}... ', newline=False)
            self.__open_prs_by_author[author] = self.code_hosting_client.get_open_pull_requests_by_author(author)
            print_fmt(green_ok())
        return self.__open_prs_by_author[author]

    def _pull_request_annotation(self, pr: PullRequest, current_user: Optional[str], *, include_url: bool = False) -> str:
        anno = pr.display_text(fmt=False)
        if current_user != pr.user:
            anno += f" ({pr.user})"
        if include_url or self._config.code_hosting_annotate_with_urls(self.code_hosting_spec.git_config_keys):
            anno += f" {pr.html_url}"
        return anno

    def __sync_annotations_to_branch_layout_file(self, prs: List[PullRequest], current_user: Optional[str],
                                                 *, include_urls: bool, verbose: bool) -> None:
        spec = self.code_hosting_spec
        for pr in prs:
            head_branch_managed = self._state.as_managed(LocalBranchShortName.of(pr.head))
            if head_branch_managed is not None:
                debug(f'{pr} corresponds to a managed branch')
                anno: str = self._pull_request_annotation(pr, current_user, include_url=include_urls)
                parent: Optional[LocalBranchShortName] = self.parent_of(head_branch_managed)
                if parent is not None:
                    counterpart = self._git.get_combined_counterpart_for_fetching_of_branch(parent)
                else:
                    counterpart = None
                upstream_tracking_branch = parent if counterpart is None else '/'.join(counterpart.split('/')[1:])

                if pr.base != upstream_tracking_branch:
                    warn(
                        f'branch <b>{pr.head}</b> has a different base in {pr.display_text()} (<b>{pr.base}</b>) '
                        f'than in machete file ({f"<b>{parent}</b>" if parent else "<none, is a root>"})')
                    anno += (f" WRONG {spec.pr_short_name} {spec.base_branch_name.upper()} or MACHETE PARENT? "
                             f"{spec.pr_short_name} has {pr.base}")
                old_annotation_text = ''
                old_annotation_qualifiers = Qualifiers()
                old_annotation = self._state.get_annotation(head_branch_managed)
                if old_annotation is not None:
                    old_annotation_text = old_annotation.text_without_qualifiers
                    old_annotation_qualifiers = old_annotation.qualifiers

                if pr.user != current_user and old_annotation_qualifiers.is_default():
                    if verbose:
                        print_fmt(f'Annotating <b>{pr.head}</b> as `{anno} rebase=no push=no`')
                    self._state.set_annotation(head_branch_managed, Annotation(anno, Qualifiers(rebase=False, push=False)))
                elif old_annotation_text != anno:
                    if verbose:
                        print_fmt(f'Annotating <b>{pr.head}</b> as `{anno}`')
                    self._state.set_annotation(head_branch_managed, Annotation(anno, old_annotation_qualifiers))
            else:
                debug(f'{pr} does NOT correspond to a managed branch')
        self.save_branch_layout_file()

    def __get_url_for_remote(self) -> Dict[str, str]:
        def iter_remote_url_pairs() -> Iterator[Tuple[str, str]]:
            for remote_name in self._git.get_remotes():
                url = self._git.get_url_of_remote(remote_name)
                if url:
                    yield remote_name, url
        return dict(iter_remote_url_pairs())

    def __get_remote_name_for_org_and_repo(self, domain: str, org_and_repo: OrganizationAndRepository) -> Optional[str]:
        """
        Check if the given remote (as identified by `remote_url`) is already added to local git remotes,
        because it may happen that the local git remote's name is different from the name of organization on code hosting site.
        """
        for remote, url in self.__get_url_for_remote().items():
            if is_matching_remote_url(domain, url) and OrganizationAndRepository.from_url(domain, url) == org_and_repo:
                return remote
        return None

    def __get_sync_to_remote_status_against(self, *, branch: LocalBranchShortName, remote: str) -> SyncToRemoteStatus:
        # Unlike `git.get_combined_remote_sync_status`, which compares the branch against its tracking/inferred
        # counterpart (which may live on a different remote), this compares it specifically against `remote` -
        # the remote determined by the code-hosting logic, i.e. the only remote that {github,gitlab} commands push to.
        remote_branch = RemoteBranchShortName(f"{remote}/{branch}")
        if not self._git.get_commit_hash_by_revision(remote_branch):
            return SyncToRemoteStatus.UNTRACKED
        return self._git.get_relation_to_remote_counterpart(branch, remote_branch)

    def sync_before_creating_pull_request(self, *, opt_yes: bool) -> None:
        spec = self.code_hosting_spec
        self.expect_at_least_one_managed_branch()
        self._mark_trailing_blank_line()

        current_branch = self._git.get_current_branch()
        if current_branch not in self.managed_branches:
            self.add(opt_branch=current_branch,
                     opt_onto=None,
                     opt_as_first_child=False,
                     opt_as_root=False,
                     opt_yes=opt_yes,
                     verbose=True,
                     switch_head_if_new_branch=True)
            if current_branch not in self.managed_branches:
                subcommand = "create-" + spec.pr_short_name.lower()
                raise MacheteException(
                    f"Subcommand `{subcommand}` can NOT be executed on the branch"
                    " that is not managed by git machete (is not present in branch layout file).\n"
                    "To successfully execute this command "
                    "either add current branch to the file via commands `add`, "
                    "`discover` or `edit` or agree on adding the branch to the "
                    f"branch layout file during the execution of `{subcommand}` subcommand.")

        up_branch: Optional[LocalBranchShortName] = self.parent_of(current_branch)
        if not up_branch:
            raise MacheteException(
                f'Branch <b>{current_branch}</b> does not have a parent branch (it is a root), '
                f'{spec.base_branch_name} branch for the {spec.pr_short_name} cannot be established.')

        if self._git.is_ancestor_or_equal(current_branch.full_name(), up_branch.full_name()):
            raise MacheteException(
                f'All commits in <b>{current_branch}</b> branch are already included in <b>{up_branch}</b> branch.\n'
                f'Cannot create {spec.pr_full_name}.')

        if not self._git.get_remotes():
            raise MacheteException(
                f"Could not create {spec.pr_full_name} - there are no remote repositories!")

        domain = self.__derive_code_hosting_domain()
        remote = self.__derive_org_repo_and_remote(domain=domain, branch_used_for_tracking_data=current_branch).remote
        s = self.__get_sync_to_remote_status_against(branch=current_branch, remote=remote)
        statuses_to_push = (
            SyncToRemoteStatus.UNTRACKED,
            SyncToRemoteStatus.AHEAD_OF_REMOTE,
            SyncToRemoteStatus.DIVERGED_FROM_AND_NEWER_THAN_REMOTE)
        if s in statuses_to_push:
            anno = self._state.get_annotation(current_branch)
            if anno is None or anno.qualifiers.push:
                if s == SyncToRemoteStatus.AHEAD_OF_REMOTE:
                    self.__handle_ahead_state(
                        current_branch=current_branch,
                        remote=remote,
                        opt_push_tracked=True,
                        opt_yes=opt_yes)
                elif s == SyncToRemoteStatus.UNTRACKED:
                    self.__handle_untracked_state(
                        branch=current_branch,
                        new_remote=remote,
                        opt_push_untracked=True,
                        opt_yes=opt_yes)
                elif s == SyncToRemoteStatus.DIVERGED_FROM_AND_NEWER_THAN_REMOTE:
                    self.__handle_diverged_and_newer_state(
                        current_branch=current_branch,
                        remote=remote,
                        opt_push_tracked=True,
                        opt_yes=opt_yes)
                else:
                    raise UnexpectedMacheteException(f"Invalid sync to remote status: `{s}`.")

                self._ensure_blank_separator()
                self.status(
                    warn_when_branch_in_sync_but_fork_point_off=True,
                    opt_list_commits=False,
                    opt_list_commits_with_hashes=False,
                    opt_squash_merge_detection=SquashMergeDetection.NONE)
                self._ensure_blank_separator()

        else:
            if s == SyncToRemoteStatus.BEHIND_REMOTE:
                warn(f"branch <b>{current_branch}</b> is behind its remote counterpart. Consider using `git pull`.")
                self._ensure_blank_separator()
                ans = self.ask_if(f"Proceed with creating {spec.pr_full_name}?" + pretty_choices('y', 'Q'),
                                  f"Proceeding with {spec.pr_full_name} creation...", opt_yes=opt_yes)
            elif s == SyncToRemoteStatus.DIVERGED_FROM_AND_OLDER_THAN_REMOTE:
                warn(f"branch <b>{current_branch}</b> is diverged from and older than its remote counterpart. "
                     "Consider using `git reset --keep`.")
                self._ensure_blank_separator()
                ans = self.ask_if(f"Proceed with creating {spec.pr_full_name}?" + pretty_choices('y', 'Q'),
                                  f"Proceeding with {spec.pr_full_name} creation...", opt_yes=opt_yes)
            else:
                ans = 'y'  # only IN SYNC status is left

            if ans in ('y', 'yes'):
                return
            raise MacheteException(f'Interrupted creating {spec.pr_full_name}.')

    def sync_annotations_to_prs(self, *, include_urls: bool) -> None:
        self._init_code_hosting_client()
        current_user: Optional[str] = self.code_hosting_client.get_current_user_login()
        debug(f'Current {self.code_hosting_spec.display_name} user is <b>{current_user or "<none>"}</b>')
        relevant_open_prs = self._get_relevant_open_prs()
        self.__sync_annotations_to_branch_layout_file(relevant_open_prs, current_user, include_urls=include_urls, verbose=True)

    def create_pull_request(
            self,
            *,
            opt_base: Optional[LocalBranchShortName],
            opt_draft: bool,
            opt_title: Optional[str],
            opt_update_related_descriptions: bool,
            opt_yes: bool
    ) -> None:
        # `sync_before_creating_pull_request` (invoked from the CLI just before this call)
        # ensures the head branch is in the layout file, so narrowing to `ManagedBranchName`
        # is safe.
        head: ManagedBranchName = self.expect_in_managed_branches(self._git.get_current_branch())
        # Use provided base branch if --base flag is specified (undocumented), otherwise use parent branch from .git/machete
        base: Optional[LocalBranchShortName] = opt_base or self.parent_of(head)
        spec = self.code_hosting_spec
        if not base:
            raise UnexpectedMacheteException(f'could not determine {spec.base_branch_name} branch for {spec.pr_short_name}. '
                                             f'Branch <b>{head}</b> is a root branch.')

        domain = self.__derive_code_hosting_domain()
        head_org_repo_remote = self.__derive_org_repo_and_remote(domain=domain, branch_used_for_tracking_data=head)
        base_org_repo_remote = self.__derive_org_repo_and_remote(domain=domain, branch_used_for_tracking_data=base, is_base=True)
        debug(f"head_org_repo_remote={head_org_repo_remote}, base_org_repo_remote={base_org_repo_remote}")

        base_org_repo = base_org_repo_remote.extract_org_and_repo()
        head_org_repo = head_org_repo_remote.extract_org_and_repo()
        if base_org_repo != head_org_repo and self._config.advice_machete_create_from_fork():
            warn(f"{spec.base_branch_name} branch <b>{base}</b> lives in <b>{base_org_repo}</b> {spec.repository_name},\n"
                 f"while {spec.head_branch_name} branch <b>{head}</b> lives in <b>{head_org_repo}</b> {spec.repository_name}.\n"
                 f"git-machete will now attempt to create {spec.pr_short_name_article} {spec.pr_short_name} in <b>{base_org_repo}</b>.\n"
                 "\n"
                 f"Note that due to the limitations of {spec.display_name}'s {spec.pr_short_name} model, "
                 f"it is <b>not</b> possible to cleanly create stacked {spec.pr_short_name}s from forks.\n"
                 f"For example, in a hypothetical chain <b>some-other-branch</b> <rarrow/> <b>{head}</b> <rarrow/> <b>{base}</b>, "
                 f"{spec.pr_short_name_article} {spec.pr_short_name} from <b>some-other-branch</b> to <b>{head}</b>\n"
                 f"could <b>not</b> be created in <b>{base_org_repo}</b>, "
                 f"since its {spec.head_branch_name} branch <b>{head}</b> lives in <b>{head_org_repo}</b>.\n"
                 f"Generally, {spec.pr_short_name}s need to be created "
                 f"in whatever {spec.repository_name} the {spec.base_branch_name} branch lives.\n")

        head_remote_branch = RemoteBranchShortName(f"{head_org_repo_remote.remote}/{head}")
        remote_head_branch_exists_locally = head_remote_branch in self._git.get_remote_branches()
        base_remote_branch = RemoteBranchShortName(f"{base_org_repo_remote.remote}/{base}")
        remote_base_branch_exists_locally = base_remote_branch in self._git.get_remote_branches()

        # Check both base and head branches in a single git ls-remote call if they use the same remote
        if base_org_repo_remote.remote == head_org_repo_remote.remote:
            print_fmt(f"Checking if {spec.head_branch_name} branch <b>{head}</b> "
                      f"exists in <b>{head_org_repo_remote.remote}</b> remote... ",
                      newline=False)

            branches_existence = self._git.do_remote_branches_exist(base_org_repo_remote.remote, base, head)
            base_branch_found_on_remote = branches_existence[base]
            head_branch_found_on_remote = branches_existence[head]

            print_fmt(colored_yes_no(head_branch_found_on_remote))

            print_fmt(f"Checking if {spec.base_branch_name} branch <b>{base}</b> "
                      f"exists in <b>{base_org_repo_remote.remote}</b> remote... ",
                      newline=False)
            print_fmt(colored_yes_no(base_branch_found_on_remote))
        else:
            # Different remotes, check separately (head first, then base)
            print_fmt(f"Checking if {spec.head_branch_name} branch <b>{head}</b> "
                      f"exists in <b>{head_org_repo_remote.remote}</b> remote... ",
                      newline=False)
            head_branch_found_on_remote = self._git.does_remote_branch_exist(head_org_repo_remote.remote, head)
            print_fmt(colored_yes_no(head_branch_found_on_remote))

            print_fmt(f"Checking if {spec.base_branch_name} branch <b>{base}</b> "
                      f"exists in <b>{base_org_repo_remote.remote}</b> remote... ",
                      newline=False)
            base_branch_found_on_remote = self._git.does_remote_branch_exist(base_org_repo_remote.remote, base)
            print_fmt(colored_yes_no(base_branch_found_on_remote))

        # Check head branch first - fail fast if it was removed from remote
        # Branch was pushed before but has been removed from remote
        # (sync_before_creating_pull_request ensures the branch is pushed, so if it's missing here, it must have been removed)
        if not head_branch_found_on_remote and remote_head_branch_exists_locally:
            raise MacheteException(
                f"{spec.head_branch_name.capitalize()} branch <b>{head}</b> "
                f"has been removed from <b>{head_org_repo_remote.remote}</b> remote since the last fetch/push.\n"
                f"Do you really want to create {spec.pr_short_name_article} {spec.pr_short_name} for this branch?")

        # Check base branch - fail fast if it was removed from remote
        if not base_branch_found_on_remote and remote_base_branch_exists_locally:
            raise MacheteException(
                f"{spec.base_branch_name.capitalize()} branch <b>{base}</b> "
                f"has been removed from <b>{base_org_repo_remote.remote}</b> remote since the last fetch/push.\n"
                f"Do you really want to create {spec.pr_short_name_article} {spec.pr_short_name} to this branch?")

        # Handle missing base branch (push it if necessary)
        if not base_branch_found_on_remote:
            self.__handle_untracked_branch(
                branch=base,
                new_remote=base_org_repo_remote.remote,
                opt_push_untracked=True,
                opt_yes=opt_yes)

        self.code_hosting_client = spec.create_client(domain=domain, organization=base_org_repo_remote.organization,
                                                      repository=base_org_repo_remote.repository)
        current_user: Optional[str] = self.code_hosting_client.get_current_user_login()
        debug(f'organization is {base_org_repo_remote.organization}, repository is {base_org_repo_remote.repository}')
        debug(f'current {spec.display_name} user is ' + (current_user or '<none>'))

        fork_point = self.fork_point(head, use_overrides=True)
        commits: List[GitLogEntry] = self._git.get_commits_between(fork_point, head)

        pr_title_file_path = self._git.get_main_worktree_git_subpath('info', 'title')
        is_pr_title_file = os.path.isfile(pr_title_file_path)
        if opt_title:
            title = opt_title
        elif is_pr_title_file:
            title = slurp_file(pr_title_file_path)
        else:
            # git-machete can still see an empty range of unique commits (e.g. in case of yellow edge)
            # even though code hosting may see a non-empty range.
            # Let's use branch name as a fallback for PR title in such case.
            title = commits[0].subject if commits else head

        if self._config.code_hosting_force_description_from_commit_message(spec.git_config_keys):
            description = self._git.get_commit_data(commits[0].hash, GitFormatPatterns.MESSAGE_BODY) if commits else ''
        else:
            machete_description_path: AbsPath = self._git.get_main_worktree_git_subpath('info', 'description')
            if os.path.isfile(machete_description_path):
                description = slurp_file(machete_description_path)
            else:
                code_hosting_description_paths: List[AbsPath] = [
                    self._git.get_current_worktree_root_dir().join_fragments(*path)
                    for path in spec.pr_description_paths
                ]
                existing = find_or_none(os.path.isfile, code_hosting_description_paths)
                if existing:
                    description = slurp_file(existing)
                else:
                    description = self._git.get_commit_data(commits[0].hash, GitFormatPatterns.MESSAGE_BODY) if commits else ''

        article = "a" if opt_draft else spec.pr_short_name_article
        print_fmt(f'Creating {article} {"draft " if opt_draft else ""}{spec.pr_short_name} '
                  f'from <b>{head}</b> to <b>{base}</b>... ',
                  newline=False)

        pr: PullRequest = self.code_hosting_client.create_pull_request(
            head=head, head_org_repo=head_org_repo, base=base,
            title=title, description=description, draft=opt_draft)
        print_fmt(green_ok() + f', see `{pr.html_url}`')

        style = self._config.code_hosting_pr_description_intro_style(self.code_hosting_spec.git_config_keys)
        # If base branch has NOT originally been found on the remote,
        # we can be sure that a longer chain of PRs above the newly-created PR does NOT exist.
        # So in the default UP_ONLY mode, we can skip generating the intro completely.
        if base_branch_found_on_remote or style in (PRDescriptionIntroStyle.FULL, PRDescriptionIntroStyle.FULL_NO_BRANCHES):
            # As the description may include the reference to this PR itself (in case of a chain of >=2 PRs),
            # let's update the PR description after it's already created (so that we know the current PR's number).
            new_description = self._get_updated_pull_request_description(pr)
            if new_description.strip() != description.strip():
                print_fmt(f'Updating description of {pr.display_text()} to include '
                          f'the chain of {spec.pr_short_name}s... ',
                          newline=False)
                self.code_hosting_client.set_description_of_pull_request(pr.number, new_description)
                print_fmt(green_ok())

        milestone_path: AbsPath = self._git.get_main_worktree_git_subpath('info', 'milestone')
        if os.path.isfile(milestone_path):
            milestone = slurp_file(milestone_path).strip()
        else:
            milestone = None
        if milestone:
            print_fmt(f'Setting milestone of {pr.display_text()} to <b>{milestone}</b>... ',
                      newline=False)
            self.code_hosting_client.set_milestone_of_pull_request(pr.number, milestone=milestone)
            print_fmt(green_ok())

        if current_user:
            print_fmt(f'Adding <b>{current_user}</b> as assignee to {pr.display_text()}... ',
                      newline=False)
            self.code_hosting_client.add_assignees_to_pull_request(pr.number, [current_user])
            print_fmt(green_ok())

        reviewers_path = self._git.get_main_worktree_git_subpath('info', 'reviewers')
        if os.path.isfile(reviewers_path):
            reviewers = get_non_empty_lines(slurp_file(reviewers_path))
        else:
            reviewers = []
        if reviewers:
            print_fmt(f'Adding {", ".join(f"<b>{reviewer}</b>" for reviewer in reviewers)} '
                      f'as reviewer{"s" if len(reviewers) > 1 else ""} to {pr.display_text()}... ',
                      newline=False)
            self.code_hosting_client.add_reviewers_to_pull_request(pr.number, reviewers)
            print_fmt(green_ok())

        self._state.set_annotation(head, Annotation(self._pull_request_annotation(pr, current_user), qualifiers=Qualifiers()))
        self.save_branch_layout_file()

        if opt_update_related_descriptions:
            print(f"Updating descriptions of other {spec.pr_short_name}s...")
            self.update_pull_request_descriptions(related=True)

    def restack_pull_request(self, *, opt_update_related_descriptions: bool) -> None:
        spec = self.code_hosting_spec
        head = self._git.get_current_branch()
        _, org_repo_remote = self._init_code_hosting_client(branch_used_for_tracking_data=head)

        pr: Optional[PullRequest] = self.__get_sole_pull_request_for_head(head, ignore_if_missing=False)
        assert pr is not None

        self._git.fetch_remote(org_repo_remote.remote)

        self._mark_trailing_blank_line()
        current_branch = self._git.get_current_branch()
        remote = org_repo_remote.remote
        s = self.__get_sync_to_remote_status_against(branch=current_branch, remote=remote)
        statuses_to_push = (
            SyncToRemoteStatus.UNTRACKED,
            SyncToRemoteStatus.AHEAD_OF_REMOTE,
            SyncToRemoteStatus.DIVERGED_FROM_AND_NEWER_THAN_REMOTE)
        if s in statuses_to_push:
            anno = self._state.get_annotation(current_branch)
            if anno is not None and not anno.qualifiers.push:
                subcommand = "retarget-" + spec.pr_short_name.lower()
                raise MacheteException(
                    f'Branch <b>{current_branch}</b> is marked as `push=no`; aborting the restack.\n'
                    f'Did you want to just use `git machete {spec.git_machete_command} {subcommand}`?\n')

            print_fmt(f'Temporarily marking {pr.display_text()} as draft... ', newline=False)
            converted_to_draft = self.code_hosting_client.set_draft_status_of_pull_request(pr.number, target_draft_status=True)
            print_fmt(green_ok() if converted_to_draft else green_ok() + ' (already a draft)')

            # Note that retarget should happen BEFORE push, see issue #1222
            self.retarget_pull_request(opt_branch=head, opt_ignore_if_missing=False,
                                       opt_update_related_descriptions=opt_update_related_descriptions)

            if s == SyncToRemoteStatus.AHEAD_OF_REMOTE:
                self.__handle_ahead_state(
                    current_branch=current_branch,
                    remote=remote,
                    opt_push_tracked=True,
                    opt_yes=True)
            elif s == SyncToRemoteStatus.UNTRACKED:
                self.__handle_untracked_state(
                    branch=current_branch,
                    new_remote=remote,
                    opt_push_untracked=True,
                    opt_yes=True)
            elif s == SyncToRemoteStatus.DIVERGED_FROM_AND_NEWER_THAN_REMOTE:
                self.__handle_diverged_and_newer_state(
                    current_branch=current_branch,
                    remote=remote,
                    opt_push_tracked=True,
                    opt_yes=True)
            else:
                raise UnexpectedMacheteException(f"Invalid sync to remote status: {s}.")

            self._ensure_blank_separator()
            self.status(
                warn_when_branch_in_sync_but_fork_point_off=True,
                opt_list_commits=False,
                opt_list_commits_with_hashes=False,
                opt_squash_merge_detection=SquashMergeDetection.NONE)
            self._ensure_blank_separator()

            if converted_to_draft:
                print_fmt(f'Marking {pr.display_text()} as ready for review again... ', newline=False)
                self.code_hosting_client.set_draft_status_of_pull_request(pr.number, target_draft_status=False)
                print_fmt(green_ok())

        else:
            if s == SyncToRemoteStatus.BEHIND_REMOTE:
                warn(f"branch <b>{current_branch}</b> is behind its remote counterpart. Consider using `git pull`.\n")
            elif s == SyncToRemoteStatus.DIVERGED_FROM_AND_OLDER_THAN_REMOTE:
                warn(f"branch <b>{current_branch}</b> is diverged from and older than its remote counterpart. "
                     "Consider using `git reset --keep`.\n")
            elif s == SyncToRemoteStatus.IN_SYNC_WITH_REMOTE:
                pass
            else:  # case handled elsewhere
                raise UnexpectedMacheteException(f"Could not retarget {spec.pr_full_name}: invalid sync-to-remote status `{s}`.")

            self.retarget_pull_request(opt_branch=head, opt_ignore_if_missing=False,
                                       opt_update_related_descriptions=opt_update_related_descriptions)

    def _get_updated_pull_request_description(self, pr: PullRequest, *, author: Optional[str] = None) -> str:
        def skip_leading_empty(strs: List[str]) -> List[str]:
            return list(itertools.dropwhile(lambda line: line.strip() == '', strs))

        original_trailing_newlines = ''.join(itertools.takewhile(lambda c: c == '\n', reversed(pr.description or '')))
        lines = pr.description.strip().splitlines() if pr.description else []
        style = self._config.code_hosting_pr_description_intro_style(self.code_hosting_spec.git_config_keys)
        text_to_prepend = self.__generate_pr_description_intro(pr, style, author=author)
        lines_to_prepend = text_to_prepend.splitlines() if text_to_prepend else []
        if self.START_GIT_MACHETE_GENERATED_COMMENT in lines and self.END_GIT_MACHETE_GENERATED_COMMENT in lines:
            start_index = lines.index(self.START_GIT_MACHETE_GENERATED_COMMENT)
            end_index = lines.index(self.END_GIT_MACHETE_GENERATED_COMMENT)
            lines = lines[:start_index] + lines_to_prepend + lines[end_index + 1:]
            lines = skip_leading_empty(lines)
        else:
            # For compatibility with pre-v3.23.0 format; only affects GitHub
            if lines and '# Based on PR #' in lines[0]:
                lines = lines[1:]
            lines = lines_to_prepend + ([''] if lines_to_prepend else []) + skip_leading_empty(lines)
        return '\n'.join(lines) + original_trailing_newlines

    def retarget_pull_request(self, *, opt_branch: Optional[LocalBranchShortName],
                              opt_ignore_if_missing: bool, opt_update_related_descriptions: bool) -> None:
        head: ManagedBranchName = self.expect_in_managed_branches(opt_branch or self._git.get_current_branch())
        spec = self.code_hosting_spec
        if self.__code_hosting_client is None:
            self._init_code_hosting_client(branch_used_for_tracking_data=head)

        pr: Optional[PullRequest] = self.__get_sole_pull_request_for_head(
            head, ignore_if_missing=opt_ignore_if_missing)
        if pr is None:
            return

        new_base: Optional[LocalBranchShortName] = self.parent_of(head)
        if not new_base:
            raise MacheteException(
                f'Branch <b>{head}</b> does not have a parent branch (it is a root) '
                f'even though there is an open {pr.display_text()} to <b>{pr.base}</b>.\n'
                'Consider modifying the branch layout file (`git machete edit`)'
                f' so that <b>{head}</b> is a child of <b>{pr.base}</b>.')

        pr_with_original_base = pr.copy()
        if pr.base != new_base:
            self.__check_retarget_does_not_form_cycle(pr, new_base)
            print_fmt(
                f'Switching {spec.base_branch_name} branch of {pr.display_text()} to <b>{new_base}</b>... ', newline=False)
            self.code_hosting_client.set_base_of_pull_request(pr.number, base=new_base)
            print_fmt(green_ok())
            pr.base = new_base
        else:
            print_fmt(
                f'{spec.base_branch_name.capitalize()} branch of {pr.display_text()} is already <b>{new_base}</b>')

        new_description = self._get_updated_pull_request_description(pr)
        if pr.description != new_description:
            print_fmt(f'Updating description of {pr.display_text()}... ', newline=False)
            self.code_hosting_client.set_description_of_pull_request(pr.number, description=new_description)
            print_fmt(green_ok())

        current_user: Optional[str] = self.code_hosting_client.get_current_user_login()
        anno = self._state.get_annotation(head)
        qualifiers = anno.qualifiers if anno else Qualifiers()
        self._state.set_annotation(head, Annotation(self._pull_request_annotation(pr, current_user), qualifiers))
        self.save_branch_layout_file()

        if opt_update_related_descriptions:
            print(f"Updating descriptions of other {spec.pr_short_name}s...")
            applicable_prs: List[PullRequest] = self._get_applicable_pull_requests(related_to=pr_with_original_base) \
                + self._get_applicable_pull_requests(related_to=pr)
            applicable_prs = [other_pr for other_pr in applicable_prs if other_pr.number != pr.number]

            for pr in applicable_prs:
                new_description = self._get_updated_pull_request_description(pr)
                if (pr.description or '').rstrip() != new_description.rstrip():
                    print_fmt(f'Updating description of {pr.display_text()} (<b>{pr.head} <rarrow/> {pr.base}</b>)... ', newline=False)
                    self.code_hosting_client.set_description_of_pull_request(pr.number, description=new_description)
                    pr.description = new_description
                    print_fmt(green_ok())

    def __find_retarget_cycle(self, pr: PullRequest, new_base: LocalBranchShortName) -> Optional[Tuple[List[str], PullRequest]]:
        visited_branches: Set[str] = set()

        def dfs(branch: str, path: List[str]) -> Optional[Tuple[List[str], PullRequest]]:
            # Stop at main/master to avoid false-positive cycles when there is a PR
            # from main/master in a fork to main/master in the original repo (issue #1276).
            if branch in ('main', 'master') or branch in visited_branches:
                return None
            visited_branches.add(branch)

            open_prs = self.code_hosting_client.get_open_pull_requests_by_head(LocalBranchShortName.of(branch))
            for other_pr in open_prs:
                if other_pr.base in path:
                    return path + [other_pr.base], other_pr
                result = dfs(other_pr.base, path + [other_pr.base])
                if result is not None:
                    return result
            return None

        return dfs(new_base, [pr.head, new_base])

    def __check_retarget_does_not_form_cycle(self, pr: PullRequest, new_base: LocalBranchShortName) -> None:
        cycle_and_closing_pr = self.__find_retarget_cycle(pr, new_base)
        if cycle_and_closing_pr is None:
            return
        cycle, closing_pr = cycle_and_closing_pr
        spec = self.code_hosting_spec
        cycle_display = " <rarrow/> ".join(f"<b>{branch}</b>" for branch in cycle)
        raise MacheteException(
            f"Switching {spec.base_branch_name} branch of {pr.display_text()} to <b>{new_base}</b> "
            f"would form a cycle between {spec.display_name} {spec.pr_short_name}s: {cycle_display}.\n"
            f"Consider retargeting {closing_pr.display_text()} on branch <b>{closing_pr.head}</b> first."
        )

    def __derive_code_hosting_domain(self) -> str:
        spec = self.code_hosting_spec
        return self._config.code_hosting_domain(spec.git_config_keys) or spec.default_domain

    def __derive_org_repo_and_remote(
            self,
            domain: str,
            branch_used_for_tracking_data: Optional[LocalBranchShortName] = None,
            *,
            is_base: bool = False
    ) -> OrganizationAndRepositoryAndRemote:
        spec = self.code_hosting_spec
        keys = spec.git_config_keys
        if is_base:
            remote_key, org_key, repo_key = keys.base_remote, keys.base_organization, keys.base_repository
            # The base remote falls back to the (non-base) remote; the base organization/repository have no such fallback.
            remote_from_config = self._config.code_hosting_base_remote(keys) or self._config.code_hosting_remote(keys)
            org_from_config = self._config.code_hosting_base_organization(keys)
            repo_from_config = self._config.code_hosting_base_repository(keys)
        else:
            remote_key, org_key, repo_key = keys.remote, keys.organization, keys.repository
            remote_from_config = self._config.code_hosting_remote(keys)
            org_from_config = self._config.code_hosting_organization(keys)
            repo_from_config = self._config.code_hosting_repository(keys)

        url_for_remote: Dict[str, str] = self.__get_url_for_remote()
        if not url_for_remote:
            raise MacheteException('No remotes defined for this repository (see `git remote`)')

        if org_from_config and not repo_from_config:
            raise MacheteException(f'`{org_key}` git config key is present, '
                                   f'but `{repo_key}` is missing. Both keys must be present to take effect')

        if not org_from_config and repo_from_config:
            raise MacheteException(f'`{repo_key}` git config key is present, '
                                   f'but `{org_key}` is missing. Both keys must be present to take effect')

        if remote_from_config:
            if remote_from_config not in url_for_remote:
                raise MacheteException(f'`{remote_key}` git config key points to `{remote_from_config}` remote, '
                                       'but such remote does not exist')

        if remote_from_config and org_from_config and repo_from_config:
            return OrganizationAndRepositoryAndRemote(org_from_config, repo_from_config, remote_from_config)

        if remote_from_config:
            url = url_for_remote[remote_from_config]
            org_and_repo = OrganizationAndRepository.from_url(domain, url)
            if not org_and_repo:
                raise MacheteException(f'`{remote_key}` git config key points to `{remote_from_config}` remote, '
                                       f'but its URL `{url}` does not correspond to a valid {spec.display_name} {spec.repository_name}')
            return OrganizationAndRepositoryAndRemote(org_and_repo.organization, org_and_repo.repository, remote_from_config)

        if org_from_config and repo_from_config:
            for remote, url in self.__get_url_for_remote().items():
                if is_matching_remote_url(domain, url) and \
                        OrganizationAndRepository.from_url(domain, url) == \
                        OrganizationAndRepository(org_from_config, repo_from_config):
                    return OrganizationAndRepositoryAndRemote(org_from_config, repo_from_config, remote)
            raise MacheteException(
                f'Both `{org_key}` and `{repo_key}` git config keys are defined, '
                f'but no remote seems to correspond to `{org_from_config}/{repo_from_config}` '
                f'({spec.organization_name}/{spec.repository_name}) on {spec.display_name}.\n'
                f'Consider pointing to the remote via `{remote_key}` config key')

        remote_and_organization_and_repository_from_urls: Dict[str, OrganizationAndRepositoryAndRemote] = {
            remote: OrganizationAndRepositoryAndRemote(oar.organization, oar.repository, remote) for remote, oar in (
                (remote, OrganizationAndRepository.from_url(domain, url)) for remote, url in url_for_remote.items()
            ) if oar
        }
        debug(f"remote_and_organization_and_repository_from_urls = {remote_and_organization_and_repository_from_urls}")

        if not remote_and_organization_and_repository_from_urls:
            raise MacheteException(
                'Remotes are defined for this repository, but none of them '
                f'seems to correspond to {spec.display_name} (see `git remote -v` for details).\n'
                f'It is possible that you are using a custom {spec.display_name} URL.\n'
                f'If that is the case, you can provide {spec.repository_name} information explicitly '
                f'via some or all of git config keys: \n'
                f'{spec.git_config_keys.for_locating_repo_message()}\n')

        if len(remote_and_organization_and_repository_from_urls) == 1:
            return remote_and_organization_and_repository_from_urls[list(remote_and_organization_and_repository_from_urls.keys())[0]]

        if len(remote_and_organization_and_repository_from_urls) > 1 and branch_used_for_tracking_data is not None:
            remote_for_fetching_of_branch = self._git.get_combined_remote_for_fetching_of_branch(
                branch=branch_used_for_tracking_data,
                remotes=list(remote_and_organization_and_repository_from_urls.keys()))
            if remote_for_fetching_of_branch is not None:
                return remote_and_organization_and_repository_from_urls[remote_for_fetching_of_branch]

        if 'origin' in remote_and_organization_and_repository_from_urls:
            return remote_and_organization_and_repository_from_urls['origin']

        raise MacheteException(
            f'Multiple non-origin remotes correspond to {spec.display_name} in this repository: '
            f'{", ".join(remote_and_organization_and_repository_from_urls.keys())} -> aborting. \n'
            f'You can select the {spec.repository_name} by providing some or all of git config keys:\n'
            f'{spec.git_config_keys.for_locating_repo_message()}\n')

    def _init_code_hosting_client(self,
                                  branch_used_for_tracking_data: Optional[LocalBranchShortName] = None
                                  ) -> Tuple[str, OrganizationAndRepositoryAndRemote]:
        if self.__code_hosting_client is not None:
            raise UnexpectedMacheteException("Code hosting client has already been initialized.")
        domain = self.__derive_code_hosting_domain()
        org_repo_remote = self.__derive_org_repo_and_remote(
            domain=domain, branch_used_for_tracking_data=branch_used_for_tracking_data)
        self.code_hosting_client = self.code_hosting_spec.create_client(
            domain=domain, organization=org_repo_remote.organization, repository=org_repo_remote.repository)
        return domain, org_repo_remote

    START_GIT_MACHETE_GENERATED_COMMENT = '<!-- start git-machete generated -->'
    END_GIT_MACHETE_GENERATED_COMMENT = '<!-- end git-machete generated -->'

    def __get_sole_pull_request_for_head(
            self,
            head: LocalBranchShortName,
            *,
            ignore_if_missing: bool
    ) -> Optional[PullRequest]:
        prs: List[PullRequest] = self.code_hosting_client.get_open_pull_requests_by_head(head)
        spec = self.code_hosting_spec
        org_and_repo = self.code_hosting_client.get_org_and_repo()
        if not prs:
            if ignore_if_missing:
                warn(f"no {spec.pr_short_name}s in <b>{org_and_repo}</b> "
                     f"have <b>{head}</b> as its {spec.head_branch_name} branch")
                return None
            else:
                raise MacheteException(f"No {spec.pr_short_name}s in <b>{org_and_repo}</b> "
                                       f"have <b>{head}</b> as its {spec.head_branch_name} branch")
        if len(prs) > 1:
            raise MacheteException(f"Multiple {spec.pr_short_name}s in <b>{org_and_repo}</b> "
                                   f"have <b>{head}</b> as its {spec.head_branch_name} branch: " +
                                   ", ".join(_pr.short_display_text() for _pr in prs))
        pr = prs[0]
        debug(f'found {pr}')
        return pr

    def __generate_pr_description_intro(self, pr: PullRequest, style: PRDescriptionIntroStyle, *, author: Optional[str] = None) -> str:
        if style == PRDescriptionIntroStyle.NONE:
            return ''

        if self.__all_open_prs is not None:
            prs_for_base_branch = list(filter(lambda _pr: _pr.head == pr.base, self.__all_open_prs))
        else:
            # For determining the PR chain, we need to fetch all PRs from the repo.
            # We could just fetch them straight away... but this list can be quite long for commercial monorepos,
            # esp. given that GitHub and GitLab limit the single page to 100 PRs/MRs (so multiple HTTP requests may be needed).
            # As a slight optimization, in the default UP_ONLY style,
            # let's fetch the full PR list only if the current PR has a base PR at all.
            prs_for_base_branch = self.code_hosting_client.get_open_pull_requests_by_head(LocalBranchShortName(pr.base))
        if style in (PRDescriptionIntroStyle.UP_ONLY, PRDescriptionIntroStyle.UP_ONLY_NO_BRANCHES) and len(prs_for_base_branch) == 0:
            return ''
        spec = self.code_hosting_spec
        pr_short_name = spec.pr_short_name
        br_before_branches = ' <br>' if spec.pr_intro_br_before_branches else ''

        pr_up_path = list(reversed(self.__get_upwards_path_including_pr(pr, author=author)))
        if style in (PRDescriptionIntroStyle.FULL, PRDescriptionIntroStyle.FULL_NO_BRANCHES):
            pr_down_tree = self.__get_downwards_tree_excluding_pr(pr, author=author)
        else:
            pr_down_tree = []
        if len(pr_up_path) == 1 and pr_down_tree == []:
            return ''

        prepend = f'{self.START_GIT_MACHETE_GENERATED_COMMENT}\n\n'
        # In FULL mode, we're likely to generate a non-empty intro even when there are NO parent PRs above
        if len(prs_for_base_branch) >= 1:
            prepend += f'# Based on {prs_for_base_branch[0].display_text(fmt=False)}\n\n'

        if pr_down_tree and len(pr_up_path) > 1:
            prepend += f'## Chain of upstream {pr_short_name}s & tree of downstream {pr_short_name}s'
        elif pr_down_tree:
            prepend += f'## Tree of downstream {pr_short_name}s'
        else:
            prepend += f'## Chain of upstream {pr_short_name}s'
        current_date = date.get_current_date()
        prepend += f' as of {current_date}\n\n'

        def pr_entry(_pr: PullRequest, _depth: int) -> str:
            result = '  ' * _depth
            display_text = _pr.display_text(fmt=False)
            explicit_title = f' _{_pr.title}_' if spec.pr_intro_explicit_title else ''
            if style in (PRDescriptionIntroStyle.UP_ONLY, PRDescriptionIntroStyle.FULL):
                if _pr.number == pr.number:
                    result += f'* **{display_text}{explicit_title} (THIS ONE)**:{br_before_branches}\n'
                else:
                    result += f'* {display_text}{explicit_title}:{br_before_branches}\n'
                result += '  ' * _depth
                result += f'  `{_pr.base}` ← `{_pr.head}`\n\n'
            else:
                if _pr.number == pr.number:
                    result += f'* **{display_text}{explicit_title} (THIS ONE)**\n\n'
                else:
                    result += f'* {display_text}{explicit_title}\n\n'
            return result

        base_depth = 0
        for up_pr in pr_up_path:
            prepend += pr_entry(up_pr, base_depth)
            base_depth += 1
        for (down_pr, depth) in pr_down_tree:
            prepend += pr_entry(down_pr, base_depth + depth)
        prepend += f'{self.END_GIT_MACHETE_GENERATED_COMMENT}\n'
        return prepend

    def update_pull_request_descriptions(
        self, *,
            all: bool = False,
            by: Optional[str] = None,
            mine: bool = False,
            related: bool = False
    ) -> None:
        spec = self.code_hosting_spec
        if self.__code_hosting_client is None:
            self._init_code_hosting_client()

        current_user: Optional[str] = self.code_hosting_client.get_current_user_login()
        if not current_user and mine:
            msg = (f"could not determine current user name, please check that the {spec.display_name} API token provided by one of the: "
                   f"{spec.token_providers_message}is valid.")
            raise MacheteException(msg)

        if related:
            head = self._git.get_current_branch()
            related_to = self.__get_sole_pull_request_for_head(head, ignore_if_missing=False)
        else:
            related_to = None
        author = current_user if mine else by
        applicable_prs: List[PullRequest] = self._get_applicable_pull_requests(
            all=all, by=author, related_to=related_to)
        debug("applicable PRs: " + ", ".join(pr.display_text() for pr in applicable_prs))

        for pr in applicable_prs:
            new_description = self._get_updated_pull_request_description(pr, author=author)
            if pr.description != new_description:
                print_fmt(f'Updating description of {pr.display_text()} (<b>{pr.head} <rarrow/> {pr.base}</b>)... ', newline=False)
                self.code_hosting_client.set_description_of_pull_request(pr.number, description=new_description)
                pr.description = new_description
                print_fmt(green_ok())

    def checkout_pull_requests(
        self,
            pr_numbers: Optional[List[int]],
            *,
            all: bool = False,
            by: Optional[str] = None,
            mine: bool = False,
            fail_on_missing_current_user_for_my_open_prs: bool = False
    ) -> None:
        spec = self.code_hosting_spec
        domain, org_repo_remote = self._init_code_hosting_client()

        current_user: Optional[str] = self.code_hosting_client.get_current_user_login()
        if not current_user and mine:
            msg = (f"could not determine current user name, please check that the {spec.display_name} API token provided by one of the: "
                   f"{spec.token_providers_message}is valid.")
            if fail_on_missing_current_user_for_my_open_prs:
                raise MacheteException(msg)
            else:
                warn(msg)
                return
        if mine:
            by = current_user

        applicable_prs: List[PullRequest] = self._get_applicable_pull_requests(
            pr_numbers=pr_numbers, all=all, by=by)
        if by is None and pr_numbers and applicable_prs:
            by = applicable_prs[0].user

        debug(f'organization is {org_repo_remote.organization}, repository is {org_repo_remote.repository}')
        self._git.fetch_remote(org_repo_remote.remote)

        prs_to_annotate = set(applicable_prs)
        for pr in sorted(applicable_prs, key=lambda x: x.number):
            head_org_repo_and_git_url = self.code_hosting_client.get_org_repo_and_git_url_by_repo_id_or_none(pr.head_repo_id)
            if head_org_repo_and_git_url:
                head_org = head_org_repo_and_git_url.organization  # explicit access to attributes to satisfy vulture
                head_repo = head_org_repo_and_git_url.repository
                head_repo_git_url = head_org_repo_and_git_url.git_url
                head_org_and_repo = OrganizationAndRepository(head_org, head_repo)
                if '/'.join([org_repo_remote.remote, pr.head]) not in self._git.get_remote_branches():
                    remote_already_added: Optional[str] = self.__get_remote_name_for_org_and_repo(domain, head_org_and_repo)
                    if remote_already_added:
                        remote_to_fetch = remote_already_added
                    else:
                        remote_to_fetch = head_org
                        if remote_to_fetch not in self._git.get_remotes():
                            self._git.add_remote(remote_to_fetch, head_repo_git_url)
                    if org_repo_remote.remote != remote_to_fetch:
                        self._git.fetch_remote(remote_to_fetch)
                    if '/'.join([remote_to_fetch, pr.head]) not in self._git.get_remote_branches():
                        raise MacheteException(
                            f"Could not check out {pr.display_text()} "
                            f"because branch <b>{pr.head}</b> is already deleted from <b>{remote_to_fetch}</b>.")
            else:
                warn(f'{pr.display_text()} comes from fork and its {spec.repository_name} is already deleted. '
                     f'No remote tracking data will be set up for <b>{pr.head}</b> branch.')
                refspec = f'{self.code_hosting_client.get_ref_name_for_pull_request(pr.number)}:{pr.head}'
                self._git.fetch_refspec(org_repo_remote.remote, refspec)
                self._git.checkout_in_current_worktree(LocalBranchShortName.of(pr.head))
            if pr.state in ('closed', 'merged'):
                warn(f'{pr.display_text()} is already closed.')
            debug(f'found {pr}')

            pr_path: List[PullRequest] = self.__get_upwards_path_including_pr(pr, author=by)
            prs_to_annotate.update(pr_path)
            reversed_pr_path: List[PullRequest] = pr_path[::-1]  # need to add from root downwards
            if reversed_pr_path[0].base not in self.managed_branches:
                self.add(
                    opt_branch=LocalBranchShortName.of(reversed_pr_path[0].base),
                    opt_as_first_child=False,
                    opt_as_root=True,
                    opt_onto=None,
                    opt_yes=True,
                    verbose=False,
                    switch_head_if_new_branch=False)
            for pr_on_path in reversed_pr_path:
                if pr_on_path.head not in self.managed_branches:
                    self.add(
                        opt_branch=LocalBranchShortName.of(pr_on_path.head),
                        opt_onto=LocalBranchShortName.of(pr_on_path.base),
                        opt_as_first_child=False,
                        opt_as_root=False,
                        opt_yes=True,
                        verbose=False,
                        switch_head_if_new_branch=False)
                    print_fmt(f"{pr_on_path.display_text()} checked out at local branch <b>{pr_on_path.head}</b>")

        debug(f'Current {spec.display_name} user is ' + (current_user or '<none>'))
        self.__sync_annotations_to_branch_layout_file(list(prs_to_annotate), current_user=current_user, include_urls=False, verbose=False)
        if len(applicable_prs) == 1:
            self._git.checkout_in_current_worktree(LocalBranchShortName.of(applicable_prs[0].head))

    def __get_downwards_tree_excluding_pr(self, original_pr: PullRequest, *, author: Optional[str] = None) -> List[Tuple[PullRequest, int]]:
        """Returns pairs of (PR, depth below the given PR)"""

        visited_head_branches: Set[str] = set([])

        def reverse_pr_dfs(pr: PullRequest, depth: int) -> Iterator[Tuple[PullRequest, int]]:
            visited_head_branches.add(pr.head)
            down_prs = filter(lambda x: x.base == pr.head, self._get_relevant_open_prs(author=author))
            for down_pr in sorted(down_prs, key=lambda x: x.number):
                if down_pr.head not in visited_head_branches:
                    yield (down_pr, depth + 1)
                    yield from reverse_pr_dfs(down_pr, depth + 1)

        return list(reverse_pr_dfs(original_pr, 0))

    def __get_upwards_path_including_pr(self, original_pr: PullRequest, *, author: Optional[str] = None) -> List[PullRequest]:
        visited_head_branches: List[str] = [original_pr.head]
        path: List[PullRequest] = [original_pr]
        pr_base: Optional[str] = original_pr.base
        while pr_base:
            # The chain needs to stop at main/master branches
            # to avoid false-positive cycles when there's a PR from main in fork to main in the original repo.
            # See https://github.com/VirtusLab/git-machete/issues/1276
            if pr_base in ('main', 'master'):
                return path
            if pr_base in visited_head_branches:
                spec = self.code_hosting_spec
                raise MacheteException(f"There is a cycle between {spec.display_name} {spec.pr_short_name}s: " +
                                       " -> ".join(visited_head_branches + [pr_base]))
            visited_head_branches += [pr_base]
            pr = find_or_none(lambda x: x.head == pr_base, self._get_relevant_open_prs(author=author))
            path = (path + [pr]) if pr else path
            pr_base = pr.base if pr else None
        return path

    def _get_applicable_pull_requests(
            self,
            *,
            pr_numbers: Optional[List[int]] = None,
            all: bool = False,
            by: Optional[str] = None,
            related_to: Optional[PullRequest] = None
    ) -> List[PullRequest]:
        result: List[PullRequest] = []
        spec = self.code_hosting_spec
        repo_pretty = (
            f"{spec.repository_name} <b>{self.code_hosting_client.organization}</b>/<b>{self.code_hosting_client.repository}</b>")
        if pr_numbers:
            keys = spec.git_config_keys
            first_pr: Optional[PullRequest] = None
            if self._config.code_hosting_retrieve_by_author(keys):
                # Infer the author from the first given PR so chain reconstruction walks that user's PRs
                # (same as `--by`), rather than the current user's.
                first_pr = self.code_hosting_client.get_pull_request_by_number_or_none(pr_numbers[0])
                if first_pr is None:
                    raise MacheteException(
                        f"{spec.pr_short_name} {spec.pr_ordinal_char}<b>{pr_numbers[0]}</b> is not found in {repo_pretty}")
                relevant_open_prs = self._get_open_prs_by_author(first_pr.user)
            else:
                relevant_open_prs = self._get_relevant_open_prs()
            for i, pr_number in enumerate(pr_numbers):
                pr: Optional[PullRequest] = find_or_none(lambda x: x.number == pr_number, relevant_open_prs)
                if pr:
                    result.append(pr)
                elif i == 0 and first_pr is not None:
                    result.append(first_pr)
                else:
                    pr = self.code_hosting_client.get_pull_request_by_number_or_none(pr_number)
                    if pr:
                        result.append(pr)
                    else:
                        raise MacheteException(
                            f"{spec.pr_short_name} {spec.pr_ordinal_char}<b>{pr_number}</b> is not found in {repo_pretty}")
            return result
        if all:
            # The `--all` flag deliberately overrides `retrieveByAuthor` and downloads every open PR.
            all_open_prs = self._get_all_open_prs()
            if not all_open_prs:
                warn(f"currently there are no {spec.pr_full_name}s opened in {repo_pretty}")
                return []
            return all_open_prs
        elif by:
            keys = spec.git_config_keys
            if self._config.code_hosting_retrieve_by_author(keys):
                # With this key set we avoid downloading every open PR just to filter locally;
                # ask the API for this author's PRs directly. `by` may be a user other than the current one
                # (e.g. `--by=<someone-else>`), which is intentionally supported here.
                result = self._get_open_prs_by_author(by)
            else:
                result = [pr for pr in self._get_all_open_prs() if pr.user == by]
            if not result:
                warn(f"user <b>{by}</b> has no open {spec.pr_full_name} in {repo_pretty}")
                return []
            return result
        elif related_to:
            # Always update the entire stack (both parents and children) when --related is used,
            # regardless of prDescriptionIntroStyle setting.
            result = list(reversed(self.__get_upwards_path_including_pr(related_to, author=by)))
            result += [downstream_pr for downstream_pr, _ in self.__get_downwards_tree_excluding_pr(related_to, author=by)]
            return result

        raise UnexpectedMacheteException("All params passed to __get_applicable_pull_requests are empty.")

    # === Sync-to-remote state handlers (code-hosting variants) ===
    #
    # These intentionally duplicate the shape of the traverse-side handlers (see TraverseMacheteClient)
    # rather than sharing a single flag-gated implementation:
    # the code-hosting flow never offers the `yq` (push and quit) / other-remote choices nor swallows an unparsable
    # remote selection, so keeping the two flows apart is clearer than threading `is_called_from_*` flags through `base.py`.

    def __handle_untracked_branch(
            self,
            *,
            new_remote: str,
            branch: LocalBranchShortName,
            opt_push_untracked: bool,
            opt_yes: bool
    ) -> None:
        # In the {github,gitlab} flows this is only ever reached for a branch whose `<new_remote>/<branch>` counterpart
        # does not exist yet: the sync-to-remote status is computed against that exact remote (see
        # `__get_sync_to_remote_status_against`), so an already-existing counterpart yields a non-UNTRACKED status
        # handled by the ahead/diverged/etc. branches instead. Hence - unlike the traverse variant - there is no
        # remote-counterpart-already-exists case (set upstream / pull / reset / force-push) to handle here.
        ask_message = f"Push untracked branch <b>{branch}</b> to <b>{new_remote}</b>?" + pretty_choices('y', 'Q')
        ask_opt_yes_message = f"Pushing untracked branch <b>{branch}</b> to <b>{new_remote}</b>..."
        ans = self.ask_if(
            ask_message,
            ask_opt_yes_message,
            opt_yes=opt_yes,
            override_answer=None if opt_push_untracked else "N")
        if ans in ('y', 'yes'):
            self._git.push(new_remote, branch)
        else:
            raise InteractionStopped

    def __handle_untracked_state(
            self,
            *,
            branch: LocalBranchShortName,
            new_remote: str,
            opt_push_untracked: bool,
            opt_yes: bool
    ) -> None:
        # In {github,gitlab} commands the destination remote is determined by the code-hosting logic
        # (the `machete.{github,gitlab}.remote` git config key when set, otherwise the remote inferred from the
        # matching remote URL), so - unlike `traverse` - there's no generic origin/single-remote/interactive selection here.
        self._ensure_blank_separator()
        self.__handle_untracked_branch(
            new_remote=new_remote,
            branch=branch,
            opt_push_untracked=opt_push_untracked,
            opt_yes=opt_yes)

    def __handle_ahead_state(
            self,
            *,
            current_branch: LocalBranchShortName,
            remote: str,
            opt_push_tracked: bool,
            opt_yes: bool
    ) -> None:
        self._ensure_blank_separator()
        ans = self.ask_if(
            f"Push <b>{current_branch}</b> to <b>{remote}</b>?" + pretty_choices('y', 'N', 'q'),
            f"Pushing <b>{current_branch}</b> to <b>{remote}</b>...",
            override_answer=None if opt_push_tracked else "N",
            opt_yes=opt_yes
        )
        if ans in ('y', 'yes'):
            self._git.push(remote, current_branch)
        elif ans in ('q', 'quit'):
            raise InteractionStopped

    def __handle_diverged_and_newer_state(
            self,
            *,
            current_branch: LocalBranchShortName,
            remote: str,
            opt_push_tracked: bool,
            opt_yes: bool
    ) -> None:
        self._ensure_blank_separator()
        remote_branch = self._git.get_combined_counterpart_for_fetching_of_branch(current_branch)
        assert remote_branch is not None
        ans = self.ask_if(
            f"Branch <b>{current_branch}</b> diverged from (and has newer commits than) its remote counterpart <b>{remote_branch}</b>.\n"
            f"Push <b>{current_branch}</b> with force-with-lease to <b>{remote}</b>?" + pretty_choices('y', 'N', 'q'),
            f"Branch <b>{current_branch}</b> diverged from (and has newer commits than) its remote counterpart <b>{remote_branch}</b>.\n"
            f"Pushing <b>{current_branch}</b> with force-with-lease to <b>{remote}</b>...",
            override_answer=None if opt_push_tracked else "N", opt_yes=opt_yes)
        if ans in ('y', 'yes', 'yq'):
            self._git.push(remote, current_branch, force_with_lease=True)
            if ans == 'yq':
                raise InteractionStopped
        elif ans in ('q', 'quit'):
            raise InteractionStopped
