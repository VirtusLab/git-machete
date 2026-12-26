.. _slide-out:

slide-out
=========
**Usage**

.. code-block:: shell

    git machete slide-out --removed-from-remote [--delete]
    git machete slide-out [-d|--down-fork-point=<down-fork-point-commit>] [--delete]
                          [-M|--merge] [-n|--no-edit-merge|--no-interactive-rebase]
                          [--no-rebase]
                          [<branch> [<branch> [<branch> ...]]]

Remove the given branch (or multiple branches) from the branch layout.
If no branch has been specified, current branch is slid out.
If ``--removed-from-remote`` is specified, all branches that have been removed from the remote
and do **not** have a child branch are slid out instead.

Each specified branch is removed independently: its children (the ones that are **not** themselves being slid out)
are reattached to its nearest ancestor that is **not** being slid out.
Unless ``--no-rebase`` is passed, those reattached children are then synced to their new parent,
either by rebase (default) or by merge (if ``--merge`` option passed).

For example, let's assume the following dependency tree:

.. code-block::

    develop
        adjust-reads-prec
            block-cancel-order
                change-table
                    drop-location-type
                add-notification

After running ``git machete slide-out adjust-reads-prec block-cancel-order`` the tree will be reduced to:

.. code-block::

    develop
        change-table
            drop-location-type
        add-notification

and ``change-table`` and ``add-notification`` will be rebased onto develop (fork point for this rebase is configurable, see ``-d`` option below).

The most common use is to slide out a single branch whose upstream was a ``develop``/``master`` branch and that has been recently merged.

The provided branches don't need to form a chain or be related in any way --- literally any set of managed branches can be slid out at once.
When several of the slid-out branches have surviving children, each branch's children are rebased/merged onto that branch's own new parent
(unless ``--no-rebase`` is passed, in which case the children are only reattached to their new parents, never rebased or merged).

Root branches (branches without an upstream) can also be slid out.
When a root branch is slid out, its children become new root branches, and no rebase or merge is performed (since there is no upstream to rebase/merge onto).

Note: Unless ``--delete`` is passed, ``slide-out`` doesn't delete any branches from git, just removes them from the tree of branch dependencies.

Note: if a child branch is annotated with ``rebase=no`` qualifier, the rebase is not performed.
See help for :ref:`traverse` for more details on the qualifiers.

**Options**

-d, --down-fork-point=<down-fork-point-commit>    If updating by rebase, specify the alternative fork point for downstream branches for the operation.
                                                  ``git machete fork-point`` overrides for downstream branches are recommended over use of this option.
                                                  See also doc for ``--fork-point`` option in ``git machete help reapply`` and ``git machete help update``.
                                                  Not allowed if updating by merge.

--delete                                          Delete the branches after sliding them out.

-M, --merge                                       Update the downstream branch by merge rather than by rebase.
                                                  For stacked branches, rebase is recommended because merges can create tangled history.
                                                  For details, see:
                                                  https://github.com/VirtusLab/git-machete#can-i-use-git-merge-for-syncing-stacked-branches

-n                                                If updating by rebase, equivalent to ``--no-interactive-rebase``.
                                                  If updating by merge, equivalent to ``--no-edit-merge``.

--no-edit-merge                                   If updating by merge, skip opening the editor for merge commit message while doing
                                                  ``git merge`` (that is, pass ``--no-edit`` flag to the underlying ``git merge``).
                                                  Not allowed if updating by rebase.

--no-interactive-rebase                           If updating by rebase, run ``git rebase`` in non-interactive mode (without ``-i/--interactive`` flag).
                                                  Not allowed if updating by merge.

--no-rebase                                       Skip rebase/merge of downstream branches after sliding out.
                                                  Only remove the branches from the branch layout without syncing their children to the new upstream.

--removed-from-remote                             Slide out managed branches whose remote tracking branches have been deleted and that have no downstreams.
                                                  In other words, this deletes all branches except:

                                                  * those that are unmanaged,
                                                  * those that have no remote tracking branch set (unpushed),
                                                  * those whose remote tracking branches still exist (not deleted remotely),
                                                  * those that have at least one downstream (child) branch.

**Environment variables**

``GIT_MACHETE_REBASE_OPTS``
    .. include:: env-vars/git_machete_rebase_opts.rst
