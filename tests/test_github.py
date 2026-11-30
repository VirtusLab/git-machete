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
from git_machete.github import GitHubApi, GitHubToken
from git_machete.utils.exceptions import CodeHostingNotFoundException, MacheteException
from tests.base_test import BaseTest
from tests.cli_runner import assert_failure, assert_success, launch_command, rewrite_branch_layout_file
from tests.git_repository import (add_remote, check_out, commit, create_repo, create_repo_with_remote, delete_branch, new_branch, push,
                                  set_git_config_key, unset_git_config_key)
from tests.mockers import fake_executables_on_path, mock_input_returning_y, overridden_environment, temporary_home_directory
from tests.mockers_code_hosting import mock_from_url
from tests.mockers_github import (MockGitHubAPIState, mock_github_token_for_domain_fake, mock_github_token_for_domain_none, mock_pr_json,
                                  mock_urlopen)
from tests.shell import write_to_file

# A `gh` fake that fails its very first call (`gh --version`), so callers
# of `GitHubToken.for_domain(...)` fall through past `__get_token_from_gh`
# to the next provider in the chain. Used by tests that target a
# downstream provider (e.g. `~/.github-token`, `~/.config/hub`) and need
# the gh step to be deterministically out of the way.
FAKE_GH_ALWAYS_FAILS = 'import sys; sys.exit(1)'


class TestGitHub(BaseTest):

    def test_github_api_constructor(self) -> None:
        # This is solely to make mypy check if the class correctly implements abstract methods from CodeHostingApi.
        GitHubApi(domain="github.com", organization="my-org", repository="my-repo")

    def test_github_reuses_renamed_repository(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.github.GitHubToken.for_domain', mock_github_token_for_domain_none)
        state = MockGitHubAPIState.with_prs(mock_pr_json(head='feature', base='master', number=15))
        state.repositories[2].update(owner={'login': 'renamed-org'}, name='renamed-repo')
        requests = mocker.Mock(side_effect=mock_urlopen(state))
        self.patch_symbol(mocker, 'urllib.request.urlopen', requests)
        api = GitHubApi(domain='github.com', organization='example-org', repository='old-example-repo')

        api.set_base_of_pull_request(15, LocalBranchShortName.of('develop'))
        api.set_description_of_pull_request(15, 'Updated description')
        prefix = 'https://api.github.com/repos/renamed-org/renamed-repo'
        assert [(call[0][0].method, call[0][0].full_url) for call in requests.call_args_list] == [
            ('PATCH', 'https://api.github.com/repos/example-org/old-example-repo/pulls/15'),
            ('GET', 'https://api.github.com/repositories/2'),
            ('PATCH', 'https://api.github.com/repositories/2/pulls/15'),
            ('PATCH', f'{prefix}/pulls/15'),
        ]
        api.add_assignees_to_pull_request(15, ['tester'])
        assert requests.call_args[0][0].full_url == f'{prefix}/issues/15/assignees'
        assert json.loads(requests.call_args[0][0].data) == {'assignees': ['tester']}
        pulls = api.get_all_open_pull_requests()
        assert requests.call_args[0][0].full_url == f'{prefix}/pulls?per_page=100'
        assert len(pulls) == 1
        assert pulls[0].base == 'develop'
        assert pulls[0].description == 'Updated description'

        other_api = GitHubApi(domain='github.com', organization='tester', repository='repo_sandbox')
        other_api.set_description_of_pull_request(15, 'Other repository')
        assert requests.call_args[0][0].full_url == 'https://api.github.com/repos/tester/repo_sandbox/pulls/15'

    def test_github_remote_patterns(self) -> None:
        organization = 'virtuslab'
        repository = 'repo_sandbox'
        urls = [f'https://tester@github.com/{organization}/{repository}',
                f'https://github.com/{organization}/{repository}',
                f'foo-1@github.com:{organization}/{repository}',
                f'ssh://git@github.com/{organization}/{repository}']
        urls = urls + [url + '.git' for url in urls]

        for url in urls:
            org_and_repo = OrganizationAndRepository.from_url(domain=GitHubApi.DEFAULT_GITHUB_DOMAIN, url=url)
            assert org_and_repo is not None, f"for {url}"
            assert org_and_repo.organization == organization
            assert org_and_repo.repository == repository

    def test_github_remote_patterns_trailing_slash_and_ssh_port(self) -> None:
        for url in ['https://github.com/virtuslab/repo_sandbox/',
                    'https://github.com/virtuslab/repo_sandbox.git/',
                    'ssh://git@github.com:22/virtuslab/repo_sandbox.git',
                    'ssh://git@github.com:2222/virtuslab/repo_sandbox']:
            org_and_repo = OrganizationAndRepository.from_url(domain=GitHubApi.DEFAULT_GITHUB_DOMAIN, url=url)
            assert org_and_repo == OrganizationAndRepository(organization='virtuslab', repository='repo_sandbox'), f"for {url}"

    PR_COUNT_FOR_TEST_GITHUB_API_PAGINATION = 12

    @staticmethod
    def github_api_state_for_test_github_api_pagination() -> MockGitHubAPIState:
        return MockGitHubAPIState.with_prs(*[
            mock_pr_json(
                head=f'feature_{i:02d}', base='develop', number=i
            ) for i in range(TestGitHub.PR_COUNT_FOR_TEST_GITHUB_API_PAGINATION)])

    def test_github_api_pagination(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'builtins.input', mock_input_returning_y)
        self.patch_symbol(mocker, 'git_machete.github.GitHubApi.MAX_PULLS_PER_PAGE_COUNT', 3)
        self.patch_symbol(mocker, 'git_machete.github.GitHubToken.for_domain', mock_github_token_for_domain_none)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(self.github_api_state_for_test_github_api_pagination()))

        create_repo_with_remote()
        new_branch("develop")
        commit("first commit")
        push()
        for i in range(self.PR_COUNT_FOR_TEST_GITHUB_API_PAGINATION):
            check_out('develop')
            new_branch(f'feature_{i:02d}')
            commit()
            push()

        check_out('develop')
        body: str = 'develop *\n' + '\n'.join([f'feature_{i:02d}' for i in range(self.PR_COUNT_FOR_TEST_GITHUB_API_PAGINATION)]) + '\n'
        rewrite_branch_layout_file(body)

        check_out('develop')
        for i in range(self.PR_COUNT_FOR_TEST_GITHUB_API_PAGINATION):
            delete_branch(f"feature_{i:02d}")
        body = 'develop *\n'
        rewrite_branch_layout_file(body)

        launch_command('github', 'checkout-prs', '--all')
        launch_command('discover', '--checked-out-since=1 day ago')
        expected_status_output = ''.join([
            'develop *  *\n',
            '\n'.join([
                f'|\no-feature_{i:02d}  PR #{i} (some_other_user) rebase=no push=no'
                for i in range(self.PR_COUNT_FOR_TEST_GITHUB_API_PAGINATION)
            ]),
            '\n',
        ])
        assert_success(['status'], expected_status_output)

    def test_github_enterprise_domain_unauthorized_without_token(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.github.GitHubToken.for_domain', mock_github_token_for_domain_none)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(MockGitHubAPIState.with_prs()))

        create_repo_with_remote()
        set_git_config_key('machete.github.domain', '403.example.org')

        expected_error_message = (
            "GitHub API returned 403 HTTP status with error message: Forbidden\n"
            "You might not have the required permissions for this repository.\n"
            "Provide a GitHub API token with repo access.\n"
            "Visit https://403.example.org/settings/tokens to generate a new one.\n"
            "You can also use a different token provider - see git machete help github for details.")
        assert_failure(['github', 'checkout-prs', '--all'], expected_error_message)

    def test_github_enterprise_domain_unauthorized_with_token(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.github.GitHubToken.for_domain', mock_github_token_for_domain_fake)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(MockGitHubAPIState.with_prs()))

        create_repo_with_remote()
        set_git_config_key('machete.github.domain', '403.example.org')

        expected_error_message = (
            "GitHub API returned 403 HTTP status with error message: Forbidden\n"
            "Make sure that the GitHub API token provided by dummy_provider is valid "
            "and allows for access to GET https://403.example.org/api/v3/user.\n"
            "You can also use a different token provider - see git machete help github for details.")
        assert_failure(['github', 'checkout-prs', '--all'], expected_error_message)

    def test_github_404_raises_code_hosting_not_found_exception(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.github.GitHubToken.for_domain', mock_github_token_for_domain_none)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(MockGitHubAPIState.with_prs()))
        api = GitHubApi(domain='github.com', organization='example-org', repository='example-repo')

        with pytest.raises(CodeHostingNotFoundException) as exc_info:
            api._GitHubApi__fire_github_api_request('GET', '/repos/example-org/example-repo/pulls/999')  # type: ignore[attr-defined]  # noqa: E501
        assert isinstance(exc_info.value, MacheteException)
        assert type(exc_info.value) is CodeHostingNotFoundException
        assert str(exc_info.value) == (
            "GET https://api.github.com/repos/example-org/example-repo/pulls/999 request ended up in 404 response from GitHub. "
            "A valid GitHub API token is required.\n"
            "Provide a GitHub API token with repo access via one of the: \n"
            "    1. GITHUB_TOKEN environment variable\n"
            "    2. Content of the ~/.github-token file\n"
            "    3. Current auth token from the gh GitHub CLI\n"
            "    4. Current auth token from the hub GitHub CLI\n"
            " Visit https://github.com/settings/tokens to generate a new one.")

    @staticmethod
    def github_api_state_for_test_github_enterprise_domain() -> MockGitHubAPIState:
        return MockGitHubAPIState.with_prs(
            mock_pr_json(head='snickers', base='develop', number=7, user='github_user')
        )

    def test_github_enterprise_domain(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.github.GitHubToken.for_domain', mock_github_token_for_domain_fake)
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(self.github_api_state_for_test_github_enterprise_domain()))

        github_enterprise_domain = 'git.example.org'
        create_repo_with_remote()
        new_branch("develop")
        commit("first commit")
        push()
        new_branch("snickers")
        commit("second commit")
        push()
        check_out("develop")
        delete_branch("snickers")
        set_git_config_key('machete.github.domain', github_enterprise_domain)
        launch_command('github', 'checkout-prs', '--all')

    def test_github_invalid_config(self) -> None:
        create_repo_with_remote()

        @contextmanager
        def git_config_key(key: str, value: str) -> Iterator[None]:
            set_git_config_key(key, value)
            yield
            unset_git_config_key(key)

        with git_config_key('machete.github.organization', "example-org"):
            assert_failure(
                ['github', 'checkout-prs', '--all'],
                "machete.github.organization git config key is present, but machete.github.repository is missing. "
                "Both keys must be present to take effect")

        with git_config_key('machete.github.repository', "example-repo"):
            assert_failure(
                ['github', 'checkout-prs', '--all'],
                "machete.github.repository git config key is present, but machete.github.organization is missing. "
                "Both keys must be present to take effect")

        with git_config_key('machete.github.remote', "non-existent-remote"):
            assert_failure(
                ['github', 'checkout-prs', '--all'],
                "machete.github.remote git config key points to non-existent-remote remote, but such remote does not exist")

        with git_config_key('machete.github.organization', "example-org"):
            with git_config_key('machete.github.repository', "example-repo"):
                assert_failure(
                    ['github', 'checkout-prs', '--all'],
                    'Both machete.github.organization and machete.github.repository git config keys are defined, '
                    'but no remote seems to correspond to example-org/example-repo (organization/repository) on GitHub.\n'
                    'Consider pointing to the remote via machete.github.remote config key')

        add_remote("new-origin", "https://gitlab.com/example-org/example-repo.git")  # not a valid GitHub repo URL
        with git_config_key('machete.github.remote', "new-origin"):
            assert_failure(
                ['github', 'checkout-prs', '--all'],
                'machete.github.remote git config key points to new-origin remote, '
                'but its URL https://gitlab.com/example-org/example-repo.git does not correspond to a valid GitHub repository')

    def test_github_token_retrieval_order(self, mocker: MockerFixture) -> None:
        self.patch_symbol(mocker, 'git_machete.code_hosting.OrganizationAndRepository.from_url', mock_from_url)
        self.patch_symbol(mocker, 'urllib.request.urlopen', mock_urlopen(self.github_api_state_for_test_github_enterprise_domain()))

        create_repo_with_remote()
        new_branch("develop")
        commit("first commit")
        push()
        new_branch("snickers")
        commit("second commit")
        push()
        check_out("develop")
        delete_branch("snickers")

        expected_output = ["__get_token_from_env(cls=<class 'git_machete.github.GitHubToken'>): "
                           "1. Trying to find token in GITHUB_TOKEN environment variable...",
                           "__get_token_from_file_in_home_directory(cls=<class 'git_machete.github.GitHubToken'>, domain=github.com): "
                           "2. Trying to find token in ~/.github-token...",
                           "__get_token_from_gh(cls=<class 'git_machete.github.GitHubToken'>, domain=github.com): "
                           "3. Trying to find token via gh GitHub CLI...",
                           "__get_token_from_hub(cls=<class 'git_machete.github.GitHubToken'>, domain=github.com): "
                           "4. Trying to find token via hub GitHub CLI..."]

        # Empty home dir + a fake `gh` that always fails ensure every step
        # in `GitHubToken.for_domain` falls through to the next, so the
        # debug log records the full retrieval sequence.
        with temporary_home_directory(), fake_executables_on_path(gh=FAKE_GH_ALWAYS_FAILS):
            output_lines = itertools.dropwhile(
                lambda line: '__get_token_from_env' not in line,
                launch_command('github', 'anno-prs', '--debug').splitlines())
            assert [line for line in output_lines if line.startswith('__get_token')][:4] == expected_output

    def test_github_get_token_from_env_var(self) -> None:
        with overridden_environment(GITHUB_TOKEN='github_token_from_env_var'):
            github_token = GitHubToken.for_domain(domain="github.com")

        assert github_token is not None
        assert github_token.provider == '`GITHUB_TOKEN` environment variable'
        assert github_token.value == 'github_token_from_env_var'

    # Note that tox doesn't pass env vars from its env to the processes by default,
    # so we don't need to mock away GITHUB_TOKEN in the following tests, even if it's present in the env.
    # This doesn't cover the case of running from outside tox (e.g. via IntelliJ),
    # so hiding GITHUB_TOKEN might eventually become necessary.

    def test_github_get_token_from_file_in_home_directory(self) -> None:
        github_token_contents = ('ghp_mytoken_for_github_com\n'
                                 'ghp_myothertoken_for_git_example_org git.example.org\n'
                                 'ghp_yetanothertoken_for_git_example_com git.example.com')

        # A failing fake `gh` keeps the gh-fallback step deterministic for
        # the final assertion (domain=git.example.net): without this, on a
        # host with `gh` actually installed, the call would proceed to the
        # real binary and might be slow / produce surprising output.
        with temporary_home_directory() as home, fake_executables_on_path(gh=FAKE_GH_ALWAYS_FAILS):
            write_to_file(os.path.join(home, '.github-token'), github_token_contents)

            domain = GitHubApi.DEFAULT_GITHUB_DOMAIN
            github_token = GitHubToken.for_domain(domain=domain)
            assert github_token is not None
            assert github_token.provider == f'auth token for {domain} from `~/.github-token`'
            assert github_token.value == 'ghp_mytoken_for_github_com'

            # Line ends with \n
            domain = 'git.example.org'
            github_token = GitHubToken.for_domain(domain=domain)
            assert github_token is not None
            assert github_token.provider == f'auth token for {domain} from `~/.github-token`'
            assert github_token.value == 'ghp_myothertoken_for_git_example_org'

            # Last line, doesn't end with \n
            domain = 'git.example.com'
            github_token = GitHubToken.for_domain(domain=domain)
            assert github_token is not None
            assert github_token.provider == f'auth token for {domain} from `~/.github-token`'
            assert github_token.value == 'ghp_yetanothertoken_for_git_example_com'

            assert GitHubToken.for_domain(domain='git.example.net') is None

    def test_github_get_token_from_gh_when_version_check_fails(self) -> None:
        fake_gh = textwrap.dedent("""\
            import sys
            sys.stderr.write('unknown error')
            sys.exit(1)
        """)
        with temporary_home_directory(), fake_executables_on_path(gh=fake_gh):
            assert GitHubToken.for_domain(domain='git.example.com') is None

    def test_github_get_token_from_gh_pre_2_17_no_token(self) -> None:
        # `gh` versions prior to 2.17.0 don't have `gh auth token`; the
        # token (if any) has to be parsed from `gh auth status --show-token`.
        # Output without a "Token:" line means "no token configured".
        fake_gh = textwrap.dedent("""\
            import sys
            args = sys.argv[1:]
            if args == ['--version']:
                print('gh version 2.0.0 (2099-12-31)')
                print('https://github.com/cli/cli/releases/tag/v2.0.0')
                sys.exit(0)
            if args[:2] == ['auth', 'status']:
                sys.stderr.write(
                    'You are not logged into any GitHub hosts. '
                    'Run gh auth login to authenticate.')
                sys.exit(0)
            sys.exit(99)
        """)
        with temporary_home_directory(), fake_executables_on_path(gh=fake_gh):
            assert GitHubToken.for_domain(domain='git.example.com') is None

    def test_github_get_token_from_gh_pre_2_17_with_token(self) -> None:
        fake_gh = textwrap.dedent("""\
            import sys
            args = sys.argv[1:]
            if args == ['--version']:
                print('gh version 2.16.0 (2099-12-31)')
                print('https://github.com/cli/cli/releases/tag/v2.16.0')
                sys.exit(0)
            if args[:2] == ['auth', 'status']:
                sys.stderr.write(
                    'github.com\\n'
                    '  ✓ Logged in to git.example.com as Foo Bar'
                    ' (/Users/foo_bar/.config/gh/hosts.yml)\\n'
                    '  ✓ Token: ghp_mytoken_for_github_com_from_gh_cli\\n'
                    '  ✓ Token scopes: gist, read:discussion, read:org, repo, workflow')
                sys.exit(0)
            sys.exit(99)
        """)
        with temporary_home_directory(), fake_executables_on_path(gh=fake_gh):
            github_token = GitHubToken.for_domain(domain='git.example.com')
            assert github_token is not None
            assert github_token.provider == 'auth token for git.example.com from `gh` GitHub CLI'
            assert github_token.value == 'ghp_mytoken_for_github_com_from_gh_cli'

    def test_github_get_token_from_gh_post_2_17_no_token(self) -> None:
        # As of `gh` 2.17.0, `gh auth token` is the canonical way to read
        # the token. Empty stdout means "no token configured".
        fake_gh = textwrap.dedent("""\
            import sys
            args = sys.argv[1:]
            if args == ['--version']:
                print('gh version 2.17.0 (2099-12-31)')
                print('https://github.com/cli/cli/releases/tag/v2.17.0')
                sys.exit(0)
            if args[:2] == ['auth', 'token']:
                sys.exit(0)
            sys.exit(99)
        """)
        with temporary_home_directory(), fake_executables_on_path(gh=fake_gh):
            assert GitHubToken.for_domain(domain='git.example.com') is None

    def test_github_get_token_from_gh_post_2_17_with_token(self) -> None:
        fake_gh = textwrap.dedent("""\
            import sys
            args = sys.argv[1:]
            if args == ['--version']:
                print('gh version 2.17.0 (2099-12-31)')
                print('https://github.com/cli/cli/releases/tag/v2.17.0')
                sys.exit(0)
            if args[:2] == ['auth', 'token']:
                print('ghp_mytoken_for_github_com_from_gh_cli')
                sys.exit(0)
            sys.exit(99)
        """)
        with temporary_home_directory(), fake_executables_on_path(gh=fake_gh):
            github_token = GitHubToken.for_domain(domain='git.example.com')
            assert github_token is not None
            assert github_token.provider == 'auth token for git.example.com from `gh` GitHub CLI'
            assert github_token.value == 'ghp_mytoken_for_github_com_from_gh_cli'

    # Regression test for custom/devel `gh` builds (Homebrew `--HEAD`, Arch's
    # `gh-git`, built-from-source), whose `--version` output appends a
    # `git describe`-style suffix directly after the patch number.
    def test_github_get_token_from_gh_devel_build_version(self) -> None:
        fake_gh = textwrap.dedent("""\
            import sys
            args = sys.argv[1:]
            if args == ['--version']:
                print('gh version 2.92.0-7-ga3efb25a (2026-04-30)')
                print('https://github.com/cli/cli/releases/latest')
                sys.exit(0)
            if args[:2] == ['auth', 'token']:
                print('ghp_mytoken_from_devel_gh_build')
                sys.exit(0)
            sys.exit(99)
        """)
        with temporary_home_directory(), fake_executables_on_path(gh=fake_gh):
            github_token = GitHubToken.for_domain(domain='git.example.com')
            assert github_token is not None
            assert github_token.provider == 'auth token for git.example.com from `gh` GitHub CLI'
            assert github_token.value == 'ghp_mytoken_from_devel_gh_build'

    # ~/.config/hub fallback - the three split tests below all rely on
    # `__get_token_from_gh` (step 3) returning None so step 4 (hub) is reached;
    # FAKE_GH_ALWAYS_FAILS achieves that by failing the very first `gh --version` call.

    HUB_DEFAULT_DOMAIN = GitHubApi.DEFAULT_GITHUB_DOMAIN
    HUB_CUSTOM_DOMAIN = 'git.example.org'
    CONFIG_HUB_CONTENTS = textwrap.dedent(f'''\
        {HUB_DEFAULT_DOMAIN}:
        - user: username1
          oauth_token: ghp_mytoken_for_github_com
          protocol: protocol

        {HUB_CUSTOM_DOMAIN}:
        - user: username2
          oauth_token: ghp_myothertoken_for_git_example_org
          protocol: protocol
        ''')

    def test_github_get_token_from_hub_when_domain_not_in_config(self) -> None:
        with temporary_home_directory() as home, fake_executables_on_path(gh=FAKE_GH_ALWAYS_FAILS):
            write_to_file(os.path.join(home, '.config', 'hub'), self.CONFIG_HUB_CONTENTS)
            assert GitHubToken.for_domain(domain='git.example.net') is None

    def test_github_get_token_from_hub_for_default_domain(self) -> None:
        with temporary_home_directory() as home, fake_executables_on_path(gh=FAKE_GH_ALWAYS_FAILS):
            write_to_file(os.path.join(home, '.config', 'hub'), self.CONFIG_HUB_CONTENTS)
            github_token = GitHubToken.for_domain(domain=self.HUB_DEFAULT_DOMAIN)
            assert github_token is not None
            assert github_token.provider == f'auth token for {self.HUB_DEFAULT_DOMAIN} from `hub` GitHub CLI'
            assert github_token.value == 'ghp_mytoken_for_github_com'

    def test_github_get_token_from_hub_for_custom_domain(self) -> None:
        with temporary_home_directory() as home, fake_executables_on_path(gh=FAKE_GH_ALWAYS_FAILS):
            write_to_file(os.path.join(home, '.config', 'hub'), self.CONFIG_HUB_CONTENTS)
            github_token = GitHubToken.for_domain(domain=self.HUB_CUSTOM_DOMAIN)
            assert github_token is not None
            assert github_token.provider == f'auth token for {self.HUB_CUSTOM_DOMAIN} from `hub` GitHub CLI'
            assert github_token.value == 'ghp_myothertoken_for_git_example_org'

    def test_github_invalid_flag_combinations(self) -> None:
        create_repo()
        assert_failure(["github", "anno-prs", "--draft"],
                       "--draft option is only valid with create-pr subcommand.")
        assert_failure(["github", "anno-prs", "--mine"],
                       "--mine option is only valid with checkout-prs and update-pr-descriptions subcommands.")
        assert_failure(["github", "retarget-pr", "123"],
                       "PR number is only valid with checkout-prs subcommand.")
        assert_failure(["github", "checkout-prs", "-b", "foo"],
                       "--branch option is only valid with retarget-pr subcommand.")
        assert_failure(["github", "create-pr", "--ignore-if-missing"],
                       "--ignore-if-missing option is only valid with retarget-pr subcommand.")
        assert_failure(["github", "checkout-prs", "--all", "--mine"],
                       "checkout-prs subcommand must take exactly one "
                       "of the following options: --all, --by=..., --mine, pr-number(s)")
        assert_failure(["github", "checkout-prs", "--title=foo"],
                       "--title option is only valid with create-pr subcommand.")
        assert_failure(["github", "restack-pr", "--with-urls"],
                       "--with-urls option is only valid with anno-prs subcommand.")
        assert_failure(["github", "restack-pr", "--yes"],
                       "--yes option is only valid with create-pr subcommand.")
        assert_failure(["github", "create-pr", "--by=other-user"],
                       "--by option is only valid with checkout-prs and update-pr-descriptions subcommands.")
        assert_failure(["github", "checkout-prs", "--related"],
                       "--related option is only valid with update-pr-descriptions subcommand.")
        assert_failure(["github", "update-pr-descriptions", "--all", "--related"],
                       "update-pr-descriptions subcommand takes at most one "
                       "of the following options: --all, --by=..., --mine, --related; "
                       "--related is assumed if none of these is provided.")
        assert_failure(["github", "update-pr-descriptions", "--update-related-descriptions"],
                       "--update-related-descriptions option is only valid with create-pr, restack-pr and retarget-pr subcommands.")
