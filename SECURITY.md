# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's
[private vulnerability reporting](https://github.com/professor3333/OrderWitness/security/advisories/new) for this
repository. Do not open a public issue. Include the affected version or commit, steps to reproduce and the impact you
observed. You should receive an acknowledgement within a week.

## Trust model

OrderWitness executes the test suites of the repositories it investigates. Test code is arbitrary code, so the design
assumes **reviewed repositories only**:

- Tests run in disposable environments with read-only source, no outbound network, no host credentials and resource
  limits. Each replay starts from a fresh process.
- Raw values captured from a test run stay inside the execution and verification boundary. Reports contain opaque
  handles and redacted output.
- The component that proposes an explanation cannot issue the verdict. An independent verifier, running under a
  separate identity, replays the evidence and signs the result.
- Text from source files, test output and logs is treated as data, never as instructions.

Running OrderWitness on untrusted pull requests is **out of scope**. A container shares its host's kernel, and
sandbox evidence constrains a claim to one workload. It can't prove that an arbitrary hostile program behaved
honestly.

## Supported versions

The project is in early development, and every 0.x release is a pre-release. Fixes land on `main` and ship in the
next release; only the latest release and `main` are supported. A fix is never back-ported to an older release.

| Version | Supported |
|:--|:--:|
| latest 0.x release | yes |
| `main` | yes |
| older releases | no |
