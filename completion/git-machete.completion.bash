#!/usr/bin/env bash

# Check if any of the given options appear in the current command line words.
# Usage: _git_machete_seen_opt --opt1 -o --opt2 ...
_git_machete_seen_opt() {
  local opt
  for opt in "$@"; do
    local word
    for word in "${COMP_WORDS[@]}"; do
      # Handle options with = (e.g. --onto= matches --onto=* and --onto)
      if [[ "$opt" == *"=" ]]; then
        if [[ "$word" == "${opt%=}" || "$word" == "${opt}"* ]]; then
          return 0
        fi
      else
        if [[ "$word" == "$opt" ]]; then
          return 0
        fi
      fi
    done
  done
  return 1
}

# Apply mutual exclusion to a space-separated options string.
# Each subsequent argument is a mutually-exclusive group of options (space-separated).
# If any option in a group is present on the current command line,
# all options from that group are removed from the resulting string.
# Usage: result=$(_git_machete_filter_mutex_groups "<opts>" "<group1>" "<group2>" ...)
_git_machete_filter_mutex_groups() {
  local opts=" $1 "
  shift
  local group
  for group in "$@"; do
    if _git_machete_seen_opt $group; then
      local opt
      for opt in $group; do
        opts="${opts// $opt / }"
      done
    fi
  done
  opts="${opts# }"
  opts="${opts% }"
  echo "$opts"
}

_git_machete_complete_roots() {
  local value="$1" prefix="" branch candidates=""
  if [[ $value == *,* ]]; then
    prefix="${value%,*},"
  fi
  while IFS= read -r branch; do
    if [[ ",$prefix" != *",$branch,"* ]]; then
      candidates+="$branch"$'\n'
    fi
  done < <(__git_heads)
  __gitcomp "$candidates" "$prefix" "${value##*,}"
}

_git_machete() {
  local cmds="add advance anno completion delete-unmanaged diff discover edit file fork-point github gitlab go help is-managed list log reapply rename show slide-out squash status traverse update version"
  local help_topics="$cmds config format hooks"

  local categories="addable childless managed slidable slidable-after unmanaged with-overridden-fork-point"
  local directions="down first last next prev root up"
  local github_subcommands="anno-prs checkout-prs create-pr restack-pr retarget-pr update-pr-descriptions"
  local gitlab_subcommands="anno-mrs checkout-mrs create-mr restack-mr retarget-mr update-mr-descriptions"
  local locations="current $directions"
  local opt_color_args="always auto never"
  local opt_return_to_args="HERE NEAREST-REMAINING STAY"
  local opt_squash_merge_detection_args="exact none simple"
  local opt_start_from_args="HERE ROOT FIRST-ROOT"
  local shells="bash fish zsh"

  local common_opts="--debug -h --help -v --verbose"
  local add_opts="-f --as-first-child -o --onto= -R --as-root -y --yes"
  local advance_opts="-y --yes"
  local anno_opts="-b --branch= -H --sync-github-prs -L --sync-gitlab-mrs"
  local delete_unmanaged_opts="-y --yes"
  local diff_opts="-s --stat"
  local discover_opts="-C --checked-out-since= -l --list-commits -r --roots= -y --yes"
  local fork_point_opts="--explain --inferred --override-to= --override-to-inferred --override-to-parent --unset-override"
  local githublab_anno_opts="--with-urls"
  local githublab_create_opts="--draft --title= -U --update-related-descriptions -y --yes"
  local githublab_checkout_opts="--all --by= --mine"
  local githublab_restack_opts="-U --update-related-descriptions"
  local githublab_retarget_opts="-b --branch= --ignore-if-missing -U --update-related-descriptions"
  local githublab_update_descriptions_opts="--all --by= --mine --related"
  local reapply_opts="-f --fork-point="
  local rename_opts="-b --branch= --repoint-tracking"
  local slide_out_opts="-d --down-fork-point= --delete -M --merge -n --no-edit-merge --no-interactive-rebase --no-rebase --removed-from-remote"
  local squash_opts="-f --fork-point="
  local status_opts="--color= -L --list-commits-with-hashes -l --list-commits --no-detect-squash-merges --squash-merge-detection="
  local traverse_opts="-F --fetch -H --sync-github-prs -L --sync-gitlab-mrs -l --list-commits -M --merge -n --no-detect-squash-merges --no-edit-merge --no-interactive-rebase --no-push --no-push-untracked --push --push-untracked --return-to= --squash-merge-detection= --start-from= --stop-after= -w --whole -W -y --yes"
  local update_opts="-f --fork-point= -M --merge -n --no-edit-merge --no-interactive-rebase"

  cur=${COMP_WORDS[$COMP_CWORD]}
  case $cur in
    --branch=*|--onto=*) __gitcomp_nl "$(git machete list managed 2>/dev/null)" "" "${cur##--*=}" ;;
    --by=*|--checked-out-since=*) COMPREPLY=('');;
    --color=*) __gitcomp "$opt_color_args" "" "${cur##--color=}" ;;
    --down-fork-point=*|--fork-point=*|--override-to=*) __gitcomp "$(__git_refs)" "" "${cur##--*=}" ;;
    --return-to=*) __gitcomp "$opt_return_to_args" "" "${cur##--return-to=}" ;;
    --roots=*) _git_machete_complete_roots "${cur#--roots=}" ;;
    --squash-merge-detection=*) __gitcomp "$opt_squash_merge_detection_args" "" "${cur##--squash-merge-detection=}" ;;
    --start-from=*) __gitcomp "$opt_start_from_args $(__git_heads)" "" "${cur##--start-from=}" ;;
    --stop-after=*) __gitcomp "$(__git_heads)" "" "${cur##--stop-after=}" ;;
    -*)
      case ${COMP_WORDS[2]} in
        add)
          local filtered_add_opts
          filtered_add_opts=$(_git_machete_filter_mutex_groups "$add_opts" \
            "-R --as-root -f --as-first-child" \
            "-R --as-root -o --onto=")
          __gitcomp "$common_opts $filtered_add_opts"
          ;;
        advance) __gitcomp "$common_opts $advance_opts" ;;
        anno)
          local filtered_anno_opts
          filtered_anno_opts=$(_git_machete_filter_mutex_groups "$anno_opts" \
            "-H --sync-github-prs -L --sync-gitlab-mrs")
          __gitcomp "$common_opts $filtered_anno_opts"
          ;;
        d|diff) __gitcomp "$common_opts $diff_opts" ;;
        delete-unmanaged) __gitcomp "$common_opts $delete_unmanaged_opts" ;;
        discover) __gitcomp "$common_opts $discover_opts" ;;
        fork-point)
          local filtered_fork_point_opts
          filtered_fork_point_opts=$(_git_machete_filter_mutex_groups "$fork_point_opts" \
            "--inferred --override-to= --override-to-inferred --override-to-parent --unset-override" \
            "--explain --override-to= --override-to-inferred --override-to-parent --unset-override")
          __gitcomp "$common_opts $filtered_fork_point_opts"
          ;;
        github)
          case ${COMP_WORDS[3]} in
            "anno-prs") __gitcomp "$common_opts $githublab_anno_opts" ;;
            "create-pr") __gitcomp "$common_opts $githublab_create_opts" ;;
            "checkout-prs") __gitcomp "$common_opts $githublab_checkout_opts" ;;
            "restack-pr") __gitcomp "$common_opts $githublab_restack_opts" ;;
            "retarget-pr") __gitcomp "$common_opts $githublab_retarget_opts" ;;
            "update-pr-descriptions") __gitcomp "$common_opts $githublab_update_descriptions_opts" ;;
            *) __gitcomp "$common_opts" ;;
          esac ;;
        gitlab)
          case ${COMP_WORDS[3]} in
            "anno-mrs") __gitcomp "$common_opts $githublab_anno_opts" ;;
            "create-mr") __gitcomp "$common_opts $githublab_create_opts" ;;
            "checkout-mrs") __gitcomp "$common_opts $githublab_checkout_opts" ;;
            "restack-mr") __gitcomp "$common_opts $githublab_restack_opts" ;;
            "retarget-mr") __gitcomp "$common_opts $githublab_retarget_opts" ;;
            "update-mr-descriptions") __gitcomp "$common_opts $githublab_update_descriptions_opts" ;;
            *) __gitcomp "$common_opts" ;;
          esac ;;
        reapply) __gitcomp "$common_opts $reapply_opts" ;;
        rename) __gitcomp "$common_opts $rename_opts" ;;
        slide-out)
          local filtered_slide_out_opts
          filtered_slide_out_opts=$(_git_machete_filter_mutex_groups "$slide_out_opts" \
            "--removed-from-remote -d --down-fork-point=" \
            "--removed-from-remote -M --merge" \
            "--removed-from-remote -n" \
            "--removed-from-remote --no-edit-merge" \
            "--removed-from-remote --no-interactive-rebase" \
            "--removed-from-remote --no-rebase" \
            "-M --merge -d --down-fork-point=" \
            "-M --merge --no-interactive-rebase" \
            "-M --merge --no-rebase" \
            "-n --no-edit-merge" \
            "-n --no-interactive-rebase" \
            "--no-rebase -d --down-fork-point=" \
            "--no-rebase --no-edit-merge" \
            "--no-rebase --no-interactive-rebase")
          __gitcomp "$common_opts $filtered_slide_out_opts"
          ;;
        squash) __gitcomp "$common_opts $squash_opts" ;;
        s|status) __gitcomp "$common_opts $status_opts" ;;
        t|traverse)
          local filtered_traverse_opts
          filtered_traverse_opts=$(_git_machete_filter_mutex_groups "$traverse_opts" \
            "-W -F --fetch" \
            "-W -l --list-commits" \
            "-W -w --whole" \
            "-H --sync-github-prs -L --sync-gitlab-mrs" \
            "-M --merge --no-interactive-rebase" \
            "-n --no-edit-merge" \
            "-n --no-interactive-rebase" \
            "-n -y --yes" \
            "--push --no-push" \
            "--push-untracked --no-push-untracked")
          __gitcomp "$common_opts $filtered_traverse_opts"
          ;;
        update)
          local filtered_update_opts
          filtered_update_opts=$(_git_machete_filter_mutex_groups "$update_opts" \
            "-M --merge -f --fork-point=" \
            "-M --merge --no-interactive-rebase" \
            "-n --no-edit-merge" \
            "-n --no-interactive-rebase")
          __gitcomp "$common_opts $filtered_update_opts"
          ;;
        *)
          if [[ $COMP_CWORD -eq 2 ]]; then
            __gitcomp "$common_opts --version"
          else
            __gitcomp "$common_opts"
          fi ;;
      esac ;;
    *)
      if [[ $COMP_CWORD -eq 2 ]]; then
        if [[ $cmds =~ ^$cur ]] || [[ $cmds =~ ( $cur) ]]; then
          __gitcomp "$cmds"
        else
          COMPREPLY=('')
        fi
      else
        local prev=${COMP_WORDS[COMP_CWORD-1]}
        case $prev in
          -b|--branch|-o|--onto) __gitcomp_nl "$(git machete list managed 2>/dev/null)" ;;
          --by=*|-C|--checked-out-since=*) COMPREPLY=('');;
          --color) __gitcomp "$opt_color_args" ;;
          -d|--down-fork-point|-f|--fork-point|--override-to) __gitcomp "$(__git_refs)" ;;
          # TODO (#895): we don't complete --help since it's going to be captured by git anyway
          # and results in redirection to man for `git-machete`,
          # which is only properly installed by some package systems as for now (see PACKAGES.md).
          -h) __gitcomp "$help_topics" ;;
          --return-to) __gitcomp "$opt_return_to_args" ;;
          -r|--roots) _git_machete_complete_roots "$cur" ;;
          --squash-merge-detection) __gitcomp "$opt_squash_merge_detection_args" ;;
          --start-from) __gitcomp "$opt_start_from_args $(__git_heads)" ;;
          --stop-after) __gitcomp "$(__git_heads)" ;;
          --unset-override) __gitcomp_nl "$(git machete list with-overridden-fork-point 2>/dev/null)" ;;
          *)
            case ${COMP_WORDS[2]} in
              add)
                __gitcomp_nl "$(git machete list addable 2>/dev/null)" ;;
              completion)
                __gitcomp "$shells" ;;
              d|diff|fork-point|is-managed|l|log)
                __gitcomp "$(__git_heads)" ;;
              g|go)
                if [[ $COMP_CWORD -eq 3 ]]; then
                  __gitcomp "$directions"
                else
                  COMPREPLY=('')
                fi ;;
              github)
                if [[ $COMP_CWORD -eq 3 ]]; then
                  __gitcomp "$github_subcommands"
                else
                  case ${COMP_WORDS[3]} in
                    "anno-prs") __gitcomp "$common_opts $githublab_anno_opts" ;;
                    "create-pr") __gitcomp "$common_opts $githublab_create_opts" ;;
                    "checkout-prs") __gitcomp "$common_opts $githublab_checkout_opts" ;;
                    "restack-pr") __gitcomp "$common_opts $githublab_restack_opts" ;;
                    "retarget-pr") __gitcomp "$common_opts $githublab_retarget_opts" ;;
                    "update-pr-descriptions") __gitcomp "$common_opts $githublab_update_descriptions_opts" ;;
                    *) COMPREPLY=('') ;;
                  esac
                fi ;;
              gitlab)
                if [[ $COMP_CWORD -eq 3 ]]; then
                  __gitcomp "$gitlab_subcommands"
                else
                  case ${COMP_WORDS[3]} in
                    "anno-mrs") __gitcomp "$common_opts $githublab_anno_opts" ;;
                    "create-mr") __gitcomp "$common_opts $githublab_create_opts" ;;
                    "checkout-mrs") __gitcomp "$common_opts $githublab_checkout_opts" ;;
                    "restack-mr") __gitcomp "$common_opts $githublab_restack_opts" ;;
                    "retarget-mr") __gitcomp "$common_opts $githublab_retarget_opts" ;;
                    "update-mr-descriptions") __gitcomp "$common_opts $githublab_update_descriptions_opts" ;;
                    *) COMPREPLY=('') ;;
                  esac
                fi ;;
              help)
                if [[ $COMP_CWORD -eq 3 ]]; then
                  __gitcomp "$help_topics"
                else
                  COMPREPLY=('')
                fi ;;
              list)
                if [[ $COMP_CWORD -eq 3 ]]; then
                  __gitcomp "$categories"
                elif [[ $COMP_CWORD -eq 4 && $prev == "slidable-after" ]]; then
                  __gitcomp_nl "$(git machete list slidable 2>/dev/null)"
                else
                  COMPREPLY=('')
                fi ;;
              show)
                if [[ $COMP_CWORD -eq 3 ]]; then
                  __gitcomp "$locations"
                elif [[ $COMP_CWORD -eq 4 && $prev != "current" ]]; then
                  __gitcomp_nl "$(git machete list managed 2>/dev/null)"
                else
                  COMPREPLY=('')
                fi ;;
              slide-out)
                # Suggest all managed branches, minus the ones already given earlier on this command line.
                local already_given=" ${COMP_WORDS[*]:3:COMP_CWORD-3} "
                local managed_branches="" slide_out_branch
                while IFS= read -r slide_out_branch; do
                  if [[ -n "$slide_out_branch" && "$already_given" != *" $slide_out_branch "* ]]; then
                    managed_branches+="$slide_out_branch"$'\n'
                  fi
                done < <(git machete list managed 2>/dev/null)
                __gitcomp_nl "$managed_branches" ;;
                # Not perfect (kinda-completes an empty string), but at least local file paths aren't completed by default
              *) COMPREPLY=('') ;;
            esac ;;
        esac
      fi
  esac
}
