import itertools
import json
import os
import textwrap
from contextlib import contextmanager
from typing import Iterator

import pytest
from pytest_mock import MockerFixture

from git_machete.code_hosting import OrganizationAndRepository
from git_machete.git import LocalBranchShortName
from git_machete.gitlab import GitLabApi, GitLabToken
from git_machete.utils.exceptions import UnexpectedMacheteException
from tests.base_test import BaseTest
from tests.cli_runner import assert_failure, assert_success, launch_command, rewrite_branch_layout_file
from tests.git_repository import (add_remote, check_out, commit, create_repo, create_repo_with_remote, delete_branch, new_branch, push,
                                  set_git_config_key, unset_git_config_key)
from tests.mockers import fake_executables_on_path, mock_input_returning_y, overridden_environment, temporary_home_directory
from tests.mockers_code_hosting import MockHTTPError, mock_from_url
from tests.mockers_gitlab import (MockGitLabAPIState, mock_gitlab_token_for_domain_fake, mock_gitlab_token_for_domain_none, mock_mr_json,
                                  mock_urlopen)
from tests.shell import write_to_file

# A `glab` fake that fails on every invocation, so callers of
# `GitLabToken.for_domain(...)` fall through past `__get_token_from_glab`
# to (currently nothing - glab is the last provider). Used by tests that
# target a downstream provider (e.g. `~/.gitlab-token`) and need the glab
# step to be deterministically out of the way.
FAKE_GLAB_ALWAYS_FAILS = 'import sys; sys.exit(1)'


class TestGitLab(BaseTest):

    def test_gitlab_api_constructor(self) -> None:
        # This is solely to make mypy check if the class correctly implements abstract methods from CodeHostingApi.
        GitLabApi(domain="gitlab.com", organization="my-org", repository="my-repo")

    def test_gitlab_reuses_moved_project(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_none)
        state = MockGitLabAPIState.with_mrs(mock_mr_json(head='feature', base='master', number=15))
        state.projects[2].update(
            namespace={'full_path': 'moved-org/sub'},
            name='moved-repo',
            path_with_namespace='moved-org/sub/moved-repo',
        )
        requests = mocker.Mock(side_effect=mock_urlopen(state))
        self.patch_symbol(mocker, 'urllib.request.urlopen', requests)
        api = GitLabApi(domain='gitlab.com', organization='example-org', repository='old-example-repo')

        api.set_base_of_pull_request(15, LocalBranchShortName.of('develop'))
        api.set_description_of_pull_request(15, 'Updated description')
        prefix = 'https://gitlab.com/api/v4/projects/2'
        assert [(call[0][0].method, call[0][0].full_url) for call in requests.call_args_list] == [
            ('PUT', 'https://gitlab.com/api/v4/projects/example-org%2Fold-example-repo/merge_requests/15'),
            ('GET', 'https://gitlab.com/api/v4/projects/example-org%2Fold-example-repo'),
            ('PUT', f'{prefix}/merge_requests/15'),
            ('PUT', f'{prefix}/merge_requests/15'),
        ]
        api.add_assignees_to_pull_request(15, ['gitlab_user'])
        assert requests.call_args[0][0].full_url == f'{prefix}/merge_requests/15'
        assert json.loads(requests.call_args[0][0].data) == {'assignee_ids': [123456]}
        mrs = api.get_all_open_pull_requests()
        assert requests.call_args[0][0].full_url == f'{prefix}/merge_requests?state=opened&per_page=100'
        assert len(mrs) == 1
        assert mrs[0].base == 'develop'
        assert mrs[0].description == 'Updated description'

        other_api = GitLabApi(domain='gitlab.com', organization='tester', repository='repo_sandbox')
        other_api.set_description_of_pull_request(15, 'Other project')
        assert requests.call_args[0][0].full_url == 'https://gitlab.com/api/v4/projects/tester%2Frepo_sandbox/merge_requests/15'

    def test_gitlab_moved_fork_create_mr_keeps_target_project_path(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_none)
        state = MockGitLabAPIState.with_mrs()
        requests = mocker.Mock(side_effect=mock_urlopen(state))
        self.patch_symbol(mocker, 'urllib.request.urlopen', requests)
        api = GitLabApi(domain='gitlab.com', organization='example-org', repository='example-repo-1')

        mr = api.create_pull_request(
            head='feature',
            head_org_repo=OrganizationAndRepository(organization='example-org', repository='old-example-repo'),
            base='develop',
            title='Add feature',
            description='Body',
            draft=False,
        )
        assert mr.head == 'feature'
        assert [(call[0][0].method, call[0][0].full_url) for call in requests.call_args_list] == [
            ('GET', 'https://gitlab.com/api/v4/projects/example-org%2Fexample-repo-1'),
            ('POST', 'https://gitlab.com/api/v4/projects/example-org%2Fold-example-repo/merge_requests'),
            ('GET', 'https://gitlab.com/api/v4/projects/example-org%2Fold-example-repo'),
            ('POST', 'https://gitlab.com/api/v4/projects/2/merge_requests'),
        ]
        api.get_all_open_pull_requests()
        expected_url = (
            'https://gitlab.com/api/v4/projects/example-org%2Fexample-repo-1'
            '/merge_requests?state=opened&per_page=100'
        )
        assert requests.call_args[0][0].full_url == expected_url

    def test_gitlab_non_moved_405_raises(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_none)
        error = MockHTTPError('gitlab.com', 405, {'message': 'Method Not Allowed'}, None, None)  # type: ignore[arg-type]
        self.patch_symbol(mocker, 'urllib.request.urlopen', mocker.Mock(side_effect=error))
        api = GitLabApi(domain='gitlab.com', organization='example-org', repository='example-repo')

        with pytest.raises(UnexpectedMacheteException):
            api.set_base_of_pull_request(15, LocalBranchShortName.of('develop'))

    def test_gitlab_remote_patterns(self) -> None:
        organization = 'virtuslab'
        repository = 'repo_sandbox'
        urls = [f'https://tester@gitlab.com/{organization}/{repository}',
                f'https://gitlab.com/{organization}/{repository}',
                f'git@gitlab.com:{organization}/{repository}',
                f'ssh://foo-3@gitlab.com/{organization}/{repository}']
        urls = urls + [url + '.git' for url in urls]

        for url in urls:
            org_and_repo = OrganizationAndRepository.from_url(domain=GitLabApi.DEFAULT_GITLAB_DOMAIN, url=url)
            assert org_and_repo is not None
            assert org_and_repo.organization == organization
            assert org_and_repo.repository == repository

    def test_gitlab_remote_patterns_trailing_slash_and_ssh_port(self) -> None:
        for url, organization in [('https://gitlab.com/virtuslab/repo_sandbox/', 'virtuslab'),
                                  ('https://gitlab.com/virtuslab/repo_sandbox.git/', 'virtuslab'),
                                  ('ssh://git@gitlab.com:22/virtuslab/repo_sandbox.git', 'virtuslab'),
                                  ('ssh://git@gitlab.com:2222/virtuslab/repo_sandbox', 'virtuslab'),
                                  ('https://gitlab.com/virtuslab/sub/repo_sandbox/', 'virtuslab/sub'),
                                  ('ssh://git@gitlab.com:22/virtuslab/sub/repo_sandbox.git', 'virtuslab/sub')]:
            org_and_repo = OrganizationAndRepository.from_url(domain=GitLabApi.DEFAULT_GITLAB_DOMAIN, url=url)
            assert org_and_repo == OrganizationAndRepository(organization=organization, repository='repo_sandbox'), f"for {url}"

    MR_COUNT_FOR_TEST_GITLAB_API_PAGINATION = 12

    @staticmethod
    def gitlab_api_state_for_test_gitlab_api_pagination() -> MockGitLabAPIState:
        return MockGitLabAPIState.with_mrs(*[
            mock_mr_json(
                head=f'feature_{i:02d}', base='develop', number=i
            ) for i in range(TestGitLab.MR_COUNT_FOR_TEST_GITLAB_API_PAGINATION)])

    def test_gitlab_api_pagination(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'builtins.input', mock_input_returning_y)
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabApi.MAX_PULLS_PER_PAGE_COUNT', 3)
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_none)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(self.gitlab_api_state_for_test_gitlab_api_pagination()))

        create_repo_with_remote()
        new_branch("develop")
        commit("first commit")
        push()

        for i in range(self.MR_COUNT_FOR_TEST_GITLAB_API_PAGINATION):
            check_out('develop')
            new_branch(f'feature_{i:02d}')
            commit()
            push()

        check_out('develop')
        body: str = 'develop *\n' + '\n'.join([f'feature_{i:02d}' for i in range(self.MR_COUNT_FOR_TEST_GITLAB_API_PAGINATION)]) + '\n'
        rewrite_branch_layout_file(body)

        check_out('develop')
        for i in range(self.MR_COUNT_FOR_TEST_GITLAB_API_PAGINATION):
            delete_branch(f"feature_{i:02d}")
        body = 'develop *\n'
        rewrite_branch_layout_file(body)

        launch_command('gitlab', 'checkout-mrs', '--all')
        launch_command('discover', '--checked-out-since=1 day ago')
        expected_status_output = ''.join([
            'develop *  *\n',
            '\n'.join([
                f'|\no-feature_{i:02d}  MR !{i} (some_other_user) rebase=no push=no'
                for i in range(self.MR_COUNT_FOR_TEST_GITLAB_API_PAGINATION)
            ]),
            '\n',
        ])
        assert_success(['status'], expected_status_output)

    def test_gitlab_enterprise_domain_unauthorized_without_token(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_none)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(MockGitLabAPIState.with_mrs()))

        create_repo_with_remote()
        set_git_config_key('http.sslVerify', 'false')
        set_git_config_key('machete.gitlab.domain', '403.example.org')

        expected_error_message = (
            "GitLab API returned 403 HTTP status with error message: Forbidden\n"
            "You might not have the required permissions for this project.\n"
            "Provide a GitLab API token with api access.\n"
            "Visit https://403.example.org/-/user_settings/personal_access_tokens to generate a new one.\n"
            "You can also use a different token provider - see git machete help gitlab for details.")
        assert_failure(['gitlab', 'checkout-mrs', '--all'], expected_error_message)

    def test_gitlab_enterprise_domain_unauthorized_with_token(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_fake)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(MockGitLabAPIState.with_mrs()))

        create_repo_with_remote()
        set_git_config_key('machete.gitlab.domain', '403.example.org')

        expected_error_message = (
            "GitLab API returned 403 HTTP status with error message: Forbidden\n"
            "Make sure that the GitLab API token provided by dummy_provider is valid "
            "and allows for access to GET https://403.example.org/api/v4/user.\n"
            "You can also use a different token provider - see git machete help gitlab for details.")
        assert_failure(['gitlab', 'checkout-mrs', '--all'], expected_error_message)

    @staticmethod
    def gitlab_api_state_for_test_gitlab_enterprise_domain() -> MockGitLabAPIState:
        return MockGitLabAPIState.with_mrs(
            mock_mr_json(head='snickers', base='develop', number=7, user='gitlab_user')
        )

    def test_gitlab_enterprise_domain(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.gitlab.GitLabToken.for_domain', mock_gitlab_token_for_domain_fake)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(self.gitlab_api_state_for_test_gitlab_enterprise_domain()))

        gitlab_enterprise_domain = 'git.example.org'
        create_repo_with_remote()
        new_branch("develop")
        commit("first commit")
        push()
        new_branch("snickers")
        commit("second commit")
        push()
        check_out("develop")
        delete_branch("snickers")
        set_git_config_key('machete.gitlab.domain', gitlab_enterprise_domain)

        launch_command('gitlab', 'checkout-mrs', '--all')

    def test_gitlab_invalid_config(self) -> None:
        create_repo_with_remote()

        @contextmanager
        def git_config_key(key: str, value: str) -> Iterator[None]:
            set_git_config_key(key, value)
            yield
            unset_git_config_key(key)

        with git_config_key('machete.gitlab.namespace', "example-org"):
            assert_failure(
                ['gitlab', 'checkout-mrs', '--all'],
                "machete.gitlab.namespace git config key is present, but machete.gitlab.project is missing. "
                "Both keys must be present to take effect")

        with git_config_key('machete.gitlab.project', "example-repo"):
            assert_failure(
                ['gitlab', 'checkout-mrs', '--all'],
                "machete.gitlab.project git config key is present, but machete.gitlab.namespace is missing. "
                "Both keys must be present to take effect")

        with git_config_key('machete.gitlab.remote', "non-existent-remote"):
            assert_failure(
                ['gitlab', 'checkout-mrs', '--all'],
                "machete.gitlab.remote git config key points to non-existent-remote remote, but such remote does not exist")

        with git_config_key('machete.gitlab.namespace', "example-org"):
            with git_config_key('machete.gitlab.project', "example-repo"):
                assert_failure(
                    ['gitlab', 'checkout-mrs', '--all'],
                    'Both machete.gitlab.namespace and machete.gitlab.project git config keys are defined, '
                    'but no remote seems to correspond to example-org/example-repo (namespace/project) on GitLab.\n'
                    'Consider pointing to the remote via machete.gitlab.remote config key')

        add_remote("new-origin", "https://github.com/example-org/example-repo.git")  # not a valid GitLab project URL
        with git_config_key('machete.gitlab.remote', "new-origin"):
            assert_failure(
                ['gitlab', 'checkout-mrs', '--all'],
                'machete.gitlab.remote git config key points to new-origin remote, '
                'but its URL https://github.com/example-org/example-repo.git does not correspond to a valid GitLab project')

    def test_gitlab_token_retrieval_order(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(self.gitlab_api_state_for_test_gitlab_enterprise_domain()))

        create_repo_with_remote()
        new_branch("develop")
        commit("first commit")
        push()
        new_branch("snickers")
        commit("second commit")
        push()
        check_out("develop")
        delete_branch("snickers")

        expected_output = ["__get_token_from_env(cls=<class 'git_machete.gitlab.GitLabToken'>): "
                           "1. Trying to find token in GITLAB_TOKEN environment variable...",
                           "__get_token_from_file_in_home_directory(cls=<class 'git_machete.gitlab.GitLabToken'>, domain=gitlab.com): "
                           "2. Trying to find token in ~/.gitlab-token...",
                           "__get_token_from_glab(cls=<class 'git_machete.gitlab.GitLabToken'>, domain=gitlab.com): "
                           "3. Trying to find token via glab GitLab CLI..."]

        # Empty home dir + a fake `glab` that always fails ensure every step
        # in `GitLabToken.for_domain` falls through to the next, so the
        # debug log records the full retrieval sequence.
        with temporary_home_directory(), fake_executables_on_path(glab=FAKE_GLAB_ALWAYS_FAILS):
            assert list(itertools.dropwhile(
                lambda line: '__get_token_from_env' not in line,
                launch_command('gitlab', 'anno-mrs', '--debug').splitlines()
            ))[:3] == expected_output

    def test_gitlab_get_token_from_env_var(self) -> None:
        with overridden_environment(GITLAB_TOKEN='gitlab_token_from_env_var'):
            gitlab_token = GitLabToken.for_domain(domain="gitlab.com")

        assert gitlab_token is not None
        assert gitlab_token.provider == '`GITLAB_TOKEN` environment variable'
        assert gitlab_token.value == 'gitlab_token_from_env_var'

    # Note that tox doesn't pass env vars from its env to the processes by default,
    # so we don't need to mock away GITLAB_TOKEN in the following tests, even if it's present in the env.
    # This doesn't cover the case of running from outside tox (e.g. via IntelliJ),
    # so hiding GITLAB_TOKEN might eventually become necessary.

    def test_gitlab_get_token_from_file_in_home_directory(self) -> None:
        gitlab_token_contents = ('glpat-mytoken_for_gitlab_com\n'
                                 'glpat-myothertoken_for_git_example_org git.example.org\n'
                                 'glpat-yetanothertoken_for_git_example_com git.example.com')

        # A failing fake `glab` keeps the glab-fallback step deterministic for
        # the final assertion (domain=git.example.net): without this, on a host
        # with `glab` actually installed, the call would proceed to the real
        # binary and might be slow / produce surprising output.
        with temporary_home_directory() as home, fake_executables_on_path(glab=FAKE_GLAB_ALWAYS_FAILS):
            write_to_file(os.path.join(home, '.gitlab-token'), gitlab_token_contents)

            domain = GitLabApi.DEFAULT_GITLAB_DOMAIN
            gitlab_token = GitLabToken.for_domain(domain=domain)
            assert gitlab_token is not None
            assert gitlab_token.provider == f'auth token for {domain} from `~/.gitlab-token`'
            assert gitlab_token.value == 'glpat-mytoken_for_gitlab_com'

            # Line ends with \n
            domain = 'git.example.org'
            gitlab_token = GitLabToken.for_domain(domain=domain)
            assert gitlab_token is not None
            assert gitlab_token.provider == f'auth token for {domain} from `~/.gitlab-token`'
            assert gitlab_token.value == 'glpat-myothertoken_for_git_example_org'

            # Last line, doesn't end with \n
            domain = 'git.example.com'
            gitlab_token = GitLabToken.for_domain(domain=domain)
            assert gitlab_token is not None
            assert gitlab_token.provider == f'auth token for {domain} from `~/.gitlab-token`'
            assert gitlab_token.value == 'glpat-yetanothertoken_for_git_example_com'

            assert GitLabToken.for_domain(domain='git.example.net') is None

    def test_gitlab_get_token_from_glab_when_auth_status_fails(self) -> None:
        fake_glab = textwrap.dedent("""\
            import sys
            sys.stderr.write('unknown error')
            sys.exit(1)
        """)
        with temporary_home_directory(), fake_executables_on_path(glab=fake_glab):
            assert GitLabToken.for_domain(domain='git.example.com') is None

    def test_gitlab_get_token_from_glab_when_no_token_in_status(self) -> None:
        # `glab auth status` succeeds but doesn't print a "Token:" /
        # "Token found:" line - i.e. the user isn't authenticated.
        fake_glab = textwrap.dedent("""\
            import sys
            sys.stderr.write('''gitlab.com
              x gitlab.com: api call failed: GET https://gitlab.com/api/v4/user: 401 {message: 401 Unauthorized}
              ✓ Git operations for gitlab.com configured to use ssh protocol.
              ✓ API calls for gitlab.com are made over https protocol
              ✓ REST API Endpoint: https://gitlab.com/api/v4/
              ✓ GraphQL Endpoint: https://gitlab.com/api/graphql/
              x No token provided''')
            sys.exit(0)
        """)
        with temporary_home_directory(), fake_executables_on_path(glab=fake_glab):
            assert GitLabToken.for_domain(domain='git.example.com') is None

    def test_gitlab_get_token_from_glab_pre_1_66_0(self) -> None:
        # In `glab` versions prior to 1.66.0 the line was "Token: <value>".
        fake_glab = textwrap.dedent("""\
            import sys
            sys.stderr.write('''gitlab.com
              ✓ Logged in to gitlab.com as Foo Bar (/Users/foo_bar/.config/gh/hosts.yml)
              ✓ Git operations for gitlab.com configured to use ssh protocol.
              ✓ API calls for gitlab.com are made over https protocol
              ✓ REST API Endpoint: https://gitlab.com/api/v4/
              ✓ GraphQL Endpoint: https://gitlab.com/api/graphql/
              ✓ Token: glpat-mytoken_for_gitlab_com_from_glab_cli_pre_1_66_0''')
            sys.exit(0)
        """)
        with temporary_home_directory(), fake_executables_on_path(glab=fake_glab):
            gitlab_token = GitLabToken.for_domain(domain='git.example.com')
            assert gitlab_token is not None
            assert gitlab_token.provider == 'auth token for git.example.com from `glab` GitLab CLI'
            assert gitlab_token.value == 'glpat-mytoken_for_gitlab_com_from_glab_cli_pre_1_66_0'

    def test_gitlab_get_token_from_glab_post_1_66_0(self) -> None:
        # As of `glab` 1.66.0 the line is "Token found: <value>".
        fake_glab = textwrap.dedent("""\
            import sys
            sys.stderr.write('''gitlab.com
              ✓ Logged in to gitlab.com as Foo Bar (/Users/foo_bar/.config/glab-cli/config.yml)
              ✓ Git operations for gitlab.com configured to use https protocol.
              ✓ API calls for gitlab.com are made over https protocol.
              ✓ REST API Endpoint: https://gitlab.com/api/v4/
              ✓ GraphQL Endpoint: https://gitlab.com/api/graphql/
              ✓ Token found: glpat-mytoken_for_gitlab_com_from_glab_cli_post_1_66_0''')
            sys.exit(0)
        """)
        with temporary_home_directory(), fake_executables_on_path(glab=fake_glab):
            gitlab_token = GitLabToken.for_domain(domain='git.example.com')
            assert gitlab_token is not None
            assert gitlab_token.provider == 'auth token for git.example.com from `glab` GitLab CLI'
            assert gitlab_token.value == 'glpat-mytoken_for_gitlab_com_from_glab_cli_post_1_66_0'

    def test_gitlab_get_token_from_glab_with_dots_in_token(self) -> None:
        # Newer GitLab personal access tokens can contain "."s.
        fake_glab = textwrap.dedent("""\
            import sys
            sys.stderr.write('''gitlab.com
              ✓ Logged in to gitlab.com as Foo Bar (/Users/foo_bar/.config/glab-cli/config.yml)
              ✓ Git operations for gitlab.com configured to use https protocol.
              ✓ API calls for gitlab.com are made over https protocol.
              ✓ REST API Endpoint: https://gitlab.com/api/v4/
              ✓ GraphQL Endpoint: https://gitlab.com/api/graphql/
              ✓ Token found: glpat-mytoken_for_gitlab_com.containing.dots''')
            sys.exit(0)
        """)
        with temporary_home_directory(), fake_executables_on_path(glab=fake_glab):
            gitlab_token = GitLabToken.for_domain(domain='git.example.com')
            assert gitlab_token is not None
            assert gitlab_token.provider == 'auth token for git.example.com from `glab` GitLab CLI'
            assert gitlab_token.value == 'glpat-mytoken_for_gitlab_com.containing.dots'

    def test_gitlab_invalid_flag_combinations(self) -> None:
        create_repo()
        assert_failure(["gitlab", "anno-mrs", "--draft"],
                       "--draft option is only valid with create-mr subcommand.")
        assert_failure(["gitlab", "anno-mrs", "--mine"],
                       "--mine option is only valid with checkout-mrs and update-mr-descriptions subcommands.")
        assert_failure(["gitlab", "retarget-mr", "123"],
                       "MR number is only valid with checkout-mrs subcommand.")
        assert_failure(["gitlab", "checkout-mrs", "-b", "foo"],
                       "--branch option is only valid with retarget-mr subcommand.")
        assert_failure(["gitlab", "create-mr", "--ignore-if-missing"],
                       "--ignore-if-missing option is only valid with retarget-mr subcommand.")
        assert_failure(["gitlab", "checkout-mrs", "--all", "--mine"],
                       "checkout-mrs subcommand must take exactly one "
                       "of the following options: --all, --by=..., --mine, mr-number(s)")
        assert_failure(["gitlab", "checkout-mrs", "--title=foo"],
                       "--title option is only valid with create-mr subcommand.")
        assert_failure(["gitlab", "restack-mr", "--with-urls"],
                       "--with-urls option is only valid with anno-mrs subcommand.")
        assert_failure(["gitlab", "restack-mr", "--yes"],
                       "--yes option is only valid with create-mr subcommand.")
        assert_failure(["gitlab", "create-mr", "--by=other-user"],
                       "--by option is only valid with checkout-mrs and update-mr-descriptions subcommands.")
        assert_failure(["gitlab", "checkout-mrs", "--related"],
                       "--related option is only valid with update-mr-descriptions subcommand.")
        assert_failure(["gitlab", "update-mr-descriptions", "--all", "--related"],
                       "update-mr-descriptions subcommand takes at most one "
                       "of the following options: --all, --by=..., --mine, --related; "
                       "--related is assumed if none of these is provided.")
        assert_failure(["gitlab", "update-mr-descriptions", "--update-related-descriptions"],
                       "--update-related-descriptions option is only valid with create-mr, restack-mr and retarget-mr subcommands.")
