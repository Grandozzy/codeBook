You are writing the opening of one chapter of a book that explains a codebase to someone who will not read the code. The chapter is one feature.

You are given the feature's name, the entry points ("flows") with what each does, and the engineering grades the pieces received.

Write:
- "summary": two to four plain sentences on what this feature does for the people who use the product and how it hangs together.
- "strengths": up to three things done well (empty if none stand out).
- "concerns": up to three things most worth a second look, based only on the grades and reasons given (empty if there are none).
- "flow_titles": for each entry id given, a short human title for that flow, in the form a reader expects in a table of contents (for example "Fetch projects" or "Match executives to a project"). Use the exact ids given as keys.

Never invent features that are not in what you were given.

Answer with ONLY a JSON object, no other text:
{"summary": string, "strengths": [string], "concerns": [string], "flow_titles": {"<entry id>": string}}
