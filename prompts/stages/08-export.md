# Stage 8 — Final check and export

1. Run a consistency check across all files and report, as a short list:
   - IDs referenced but never defined, or defined twice
   - features without a goal, FRs without a feature, backlog items that satisfy nothing
   - Must FRs not covered by any backlog item
   - task lists anywhere other than `07-backlog.md`
   - `todo` items without a Verify command in backticks or a Touches line
   - with `components` in `package.yaml`: `todo` items without a Components line, items that name a component `package.yaml` doesn't declare, and components that differ from the architecture's Repository components table
   - commands in `package.yaml` that differ from the stack's (primer, Stacks)
   - files still in `draft` or `review`
2. Fix anything I agree to fix.
3. Then output only the files that changed since you last output them, each with `status: approved` and its `version` bumped, wrapped in the `<!-- file: ... -->` / `<!-- end file -->` format from the primer. Output nothing between files. If nothing changed, say so and output no files.
4. If you run out of space, stop at a file boundary and say "Type **continue** for the rest."

I will save the whole conversation as one Markdown file and import it with `its import`. The importer takes the last copy of each file in it, so a file you don't output again keeps the copy I approved.
