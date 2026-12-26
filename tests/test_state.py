from git_machete.client.state import MacheteState, ManagedBranchName


def test_child_lists_remain_independent_across_tree_rebuilds() -> None:
    state = MacheteState()
    root, other = ManagedBranchName("root"), ManagedBranchName("other")
    first, last = ManagedBranchName("first"), ManagedBranchName("last")
    state.add_as_root(root)
    state.add_as_root(other)
    assert state.get_children(root) is None

    state.add_branch(last, parent=root, annotation=None)
    snapshot = state.get_children(root)
    state.add_as_child(branch=first, parent=root, as_first_child=True)
    assert snapshot == [last]
    assert state.get_children(root) == [first, last]
    assert state.get_children(other) is None

    state.reset_tree([root, other])
    assert state.get_children(root) is None
    state.wire_as_child(parent=other, child=first)
    state.wire_as_child(parent=root, child=last)
    assert state.get_children(other) == [first]
    assert state.get_children(root) == [last]
