.. _status:

status
======
**Usage**

.. code-block:: shell

    git machete s[tatus] [--color=WHEN] [--json]
                         [-l|--list-commits] [-L|--list-commits-with-hashes]
                         [--squash-merge-detection=MODE]

Display a tree-shaped status of the branches listed in the branch layout file.

Apart from simply ASCII-formatting the branch layout file, this also:

* colors the edges between upstream (parent) and downstream (children) branches:

  - :red:`red edge` means *not in sync*. The downstream branch is **not** a direct descendant of the upstream branch.

  - :yellow:`yellow edge` means *in sync but fork point off*. The downstream branch is a direct descendant of the upstream branch,
    but the :ref:`fork point<fork-point>` of the downstream branch is **not** equal to the upstream branch.

  - :green:`green edge` means *in sync*. The downstream branch is a direct descendant of the upstream branch
    and the fork point of the downstream branch is equal to the upstream branch.

  - :gray:`gray/dimmed edge` means *merged*. The downstream branch has been merged to the upstream branch,
    detected by commit equivalency (default), or by strict detection of merge commits (if ``--no-detect-squash-merges`` passed).

* prints (``untracked``/``ahead of <remote>``/``behind <remote>``/``diverged from [& older than] <remote>``) message if the branch
  is not in sync with its remote counterpart;

* displays the custom annotations (see help for :ref:`format` and :ref:`anno`) next to each branch, if present. Annotations might contain underlined branch
  qualifiers (``push=no``, ``rebase=no``, ``slide-out=no``) that control rebase and push behavior of ``traverse`` (see help for :ref:`traverse`);

* in repositories with at least one linked git worktree, displays a :green:`green label in square brackets`
  after the annotation, naming the worktree where each branch is checked out:

  - ``[<this worktree>]`` for the branch checked out in the worktree you're currently standing in (whether main or linked);
  - ``[<main worktree>]`` for the branch checked out in the main worktree when you're standing in a linked worktree;
  - ``[<worktree-basename>]`` (or a longer path suffix, if linked worktrees don't share a common parent directory) for branches in other linked worktrees;
  - no label for branches not checked out in any worktree.

* displays the output of ``machete-status-branch hook`` (see help for :ref:`hooks`), if present;

* optionally lists commits introduced on each branch if ``-l/--list-commits`` or ``-L/--list-commits-with-hashes`` is supplied.

Name of the currently checked-out branch is underlined (or shown in blue on terminals that don't support underline).

In case of :yellow:`yellow edge`, use ``-l`` or ``-L`` flag to show the exact location of the inferred fork point
(which indicates, among other things, what range of commits is going to be rebased when the branch is updated).
The inferred fork point can be always overridden manually, see help for :ref:`fork-point`.

:gray:`Gray/dimmed edge` suggests that the downstream branch can be slid out (see help for :ref:`slide-out` and :ref:`traverse`).

Use of colors can be disabled with a ``--color`` flag set to ``never``.
With ``--color=always``, git machete always emits colors.
With ``--color=auto`` (the default), it emits colors only when standard output is connected to a terminal.
When colors are disabled, relation between branches is represented in the following way (not including the hash-comments):

.. code-block::

    <branch0>
    |
    o-<branch1> *   # green (in sync with parent; asterisk for the current branch)
    | |
    | x-<branch2>   # red (not in sync with parent)
    |   |
    |   ?-<branch3> # yellow (in sync with parent, but parent is not the fork point)
    |
    m-<branch4>     # gray (merged to parent)

.. include:: git-config-keys/status.extraSpaceBeforeBranchName.rst

.. include:: git-config-keys/status.extraSpaceBeforeBranchName.example.rst

**JSON output**

With ``--json``, the same information is printed as a single JSON document on stdout, for use by scripts, CI jobs, editors and other tools.
Unlike the tree-shaped output, whose formatting may change between releases, the JSON output is a stable interface:
fields are never removed or renamed, and their meaning never changes, without a bump of ``schema_version``.
New fields can be added at any time, so consumers should ignore the fields they don't know.
Likewise, consumers should be prepared for new values of the enum-like strings listed below.

The document is always plain ASCII, never contains colors (``--color`` is ignored), and is printed only on success;
errors, as well as warnings, are written to stderr.
The command never asks any questions, and the warning about yellow edges is not printed.
The exit code does not depend on the state of the branches, it is non-zero only when the status could not be determined (for example, if the branch layout file is empty).

.. code-block:: json

    {
      "schema_version": 1,
      "squash_merge_detection": "simple",
      "roots": ["master"],
      "head": {"branch": "feature", "detached": false},
      "ongoing_operation": {
        "rebasing_branch": null, "bisecting_branch": null,
        "am": false, "cherry_pick": false, "merge": false, "revert": false
      },
      "branches": [
        {
          "name": "feature",
          "parent": "master",
          "children": [],
          "is_current": true,
          "sync_to_parent": "in_sync",
          "fork_point": {"hash": "3f2a9c0...", "overridden": false, "inferred_from": ["master"]},
          "sync_to_remote": {"status": "ahead", "remote": "origin"},
          "annotation": {
            "text": "PR #12",
            "qualifiers": {"rebase": true, "push": false, "slide_out": true, "update_merge": false}
          },
          "hook_output": null,
          "commits": null
        }
      ]
    }

(The example is abbreviated: ``branches`` lists every branch, including the root ``master``, in the order in which they appear in the branch layout file.)

Top-level fields:

* ``schema_version`` is an integer, currently ``1``.

* ``squash_merge_detection`` is the detection mode used to tell if a branch is ``merged`` (see ``--squash-merge-detection``): ``none``, ``simple`` or ``exact``.

* ``roots`` lists the root branches, in the order of the branch layout file.

* ``head.branch`` is the currently checked out branch, or ``null`` if HEAD is detached (which also happens during a rebase).
  It might be a branch that isn't listed in the branch layout file.
  ``head.detached`` is ``true`` iff ``head.branch`` is ``null``.

* ``ongoing_operation`` tells which Git operations are in progress:
  ``rebasing_branch`` and ``bisecting_branch`` are branch names or ``null``,
  while ``am``, ``cherry_pick``, ``merge`` and ``revert`` are booleans.

* ``branches`` lists all branches from the branch layout file; the parents always come before their children, as in the tree-shaped output.

Fields of each element of ``branches``:

* ``name``, ``parent`` (``null`` for roots) and ``children`` (in the order of the branch layout file) are enough to reconstruct the entire tree.

* ``is_current`` is ``true`` iff the branch is equal to ``head.branch``.

* ``sync_to_parent`` is ``null`` for roots, and otherwise one of the following:

  - ``in_sync`` (green edge),
  - ``in_sync_but_fork_point_off`` (yellow edge),
  - ``out_of_sync`` (red edge),
  - ``merged`` (gray edge).

* ``fork_point`` is ``null`` for roots (and when no fork point can be determined), and otherwise an object with the following fields:
  ``hash`` (the full hash of the fork point commit),
  ``overridden`` (``true`` if the fork point has been overridden, see :ref:`fork-point`),
  ``inferred_from`` (the branches whose unique history the fork point seems to belong to, empty if overridden or if the fork point fell back to the parent or to the common ancestor).

* ``sync_to_remote.status`` is one of:

  - ``no_remotes`` (the repository has no remotes),
  - ``untracked`` (no remote counterpart),
  - ``in_sync``,
  - ``behind``,
  - ``ahead``,
  - ``diverged_and_older`` (diverged from the remote counterpart, and older than it),
  - ``diverged_and_newer`` (diverged from the remote counterpart, and newer than it).

  ``sync_to_remote.remote`` is the name of the remote, or ``null`` for ``no_remotes`` and ``untracked``.

* ``annotation.text`` is the annotation without the qualifiers (empty if there is none; any pull request or merge request number is a part of this text),
  and ``annotation.qualifiers`` has the boolean fields ``rebase``, ``push`` and ``slide_out`` (``false`` for ``rebase=no``, ``push=no`` and ``slide-out=no`` respectively),
  and ``update_merge`` (``true`` for ``update=merge``).

* ``hook_output`` is the output of ``machete-status-branch`` hook (see help for :ref:`hooks`), or ``null`` if there is none.
  The hook is always run with ``ASCII_ONLY=true``.

* ``commits`` is ``null`` for roots and unless ``-l/--list-commits`` or ``-L/--list-commits-with-hashes`` is passed.
  Otherwise, it is the list of commits that the tree-shaped output shows for the branch, each with the fields ``hash``, ``short_hash``, ``subject`` and ``is_fork_point``.
  Hashes are always included, so ``-L`` is equivalent to ``-l`` in this mode.

If a branch from the branch layout file doesn't exist locally, it is slid out of the layout file, as in the tree-shaped output, but without asking.

**Options**

--color=WHEN                      Colorize the output; WHEN can be ``always``, ``auto`` (default: colorize only if stdout is a terminal), or ``never``.

--json                            Print the status as a JSON document instead of the tree; see the above paragraph on JSON output for details.

-l, --list-commits                Additionally list the commits introduced on each branch.

-L, --list-commits-with-hashes    Additionally list the short hashes and messages of commits introduced on each branch.

--no-detect-squash-merges         **Deprecated**, use ``--squash-merge-detection=none`` instead.
                                  Only consider *strict* (fast-forward or 2-parent) merges, rather than rebase/squash merges,
                                  when detecting if a branch is merged into its upstream (parent).

--squash-merge-detection=MODE     Specify the mode for detection of rebase/squash merges (gray edges).
                                  ``MODE`` can be ``none`` (fastest, no squash merges are detected), ``simple`` (default) or ``exact`` (slowest).
                                  See the below paragraph on ``machete.squashMergeDetection`` git config key for more details.

**Git config keys**

``machete.squashMergeDetection``
    .. include:: git-config-keys/squashMergeDetection.rst

``machete.status.extraSpaceBeforeBranchName``
    .. include:: git-config-keys/status.extraSpaceBeforeBranchName.rst
