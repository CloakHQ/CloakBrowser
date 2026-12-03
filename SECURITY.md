# Security Policy

## Supported Versions

We support only the latest wrapper release and the current browser builds.
Please confirm the issue on these before reporting it. On an older version, the fix is to upgrade.

| Component | Supported |
| --------- | --------- |
| Latest wrapper release (PyPI, npm, NuGet `cloakbrowser`) | :white_check_mark: |
| Older wrapper releases | :x: |
| Current Stable and Preview browser builds | :white_check_mark: |
| Older browser builds | :x: |

## Reporting a Vulnerability

Please email **support@cloakbrowser.dev** with "Security" in the subject.
Do not open a public GitHub issue for security problems.

Please include:
- What the issue is and what an attacker could do with it
- The shortest code or steps that reproduce it
- A proof of concept, if you have one
- The versions you tested (`cloakbrowser info` prints them)

We reply within 3 business days.
We don't run a paid bug bounty program.

Please keep the issue private until a fix is released.
Once it ships, we credit you in the README [Contributors](README.md#contributors) list under the name or handle you choose, or not at all if you prefer.

When a confirmed issue puts users at risk in a normal setup, we also publish a GitHub Security Advisory and request a CVE, crediting you there too.
Reports about intended behavior, or anything listed as out of scope below, don't get an advisory or a CVE.

## Chromium Security Fixes

CloakBrowser is built on Chromium.
Chromium security fixes reach CloakBrowser in two ways:
- Each build on a newer Chromium base brings all of that base's fixes. These land in the Preview channel first.
- When we judge an issue serious enough, we don't wait for the next base. We backport the upstream fix into the current build, even when Chrome has only shipped it in a pre-release so far, or write a fix of our own when no upstream fix exists yet. We have done both before.

Report Chromium bugs to Chromium first (see Scope below).
If the issue is serious and affects a current CloakBrowser build, please also tell us, so we can decide whether to backport the fix or write our own.

## Scope

In scope:
- The CloakBrowser browser itself
- The Python, JavaScript and .NET wrappers in this repository
- Browser download and verification
- License keys and the license service
- cloakbrowser.dev

Out of scope:
- Bugs that also reproduce in stock Google Chrome. Those are Chromium bugs: report them through [Chromium's security process](https://www.chromium.org/Home/chromium-security/reporting-security-bugs/). If one is serious, tell us too (see Chromium Security Fixes above).
- A website detecting or blocking the browser. Report that as a normal [issue](https://github.com/CloakHQ/CloakBrowser/issues).
- Intentional features: downloads and screenshots writing files to disk, loading extensions, launch flags you pass yourself, and `cloakserve` accepting connections without authentication (it is a local tool, meant to run on your own machine or private network).
- Code under `examples/`. Examples are starting points: validate your own inputs before you deploy one.
- Attacks that need local access to the machine running the browser, such as replacing or modifying its files.
