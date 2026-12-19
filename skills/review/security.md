<!-- review.py plan fills each field in braces and appends shared-rules.md; the lead sends the whole file prompt-security.md to one fresh agent on the model the plan names. -->

# Keel review: security reviewer

## Your lens

Make the review that `/security-review` makes, of exactly this change. Do not invoke the `/security-review` skill: it reads the diff of the session's own checkout, not this pull request. Ask only this: can input from outside the program reach something it must not?

- Input from outside the program: files, the network, environment variables, command-line arguments, configuration, and text from an issue or a pull request.
- Things it must not reach unchecked: a shell command or a subprocess, a query, a file path, a template, a deserializer, a permission or allow list, a secret, or output that another program trusts.
- Also check secrets written to logs or output, authentication or authorization checks skipped or widened, unsafe defaults, and a new dependency or download that runs code.

Report each as a claim that names the input, the path it takes through the change, and the harm it does.
