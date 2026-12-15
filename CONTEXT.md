# groundline

groundline checks an AI-written summary against the source it summarizes, and reports what the summary gets wrong. It is domain-neutral: what matters in a domain, such as clinical care, comes from a domain profile.

## Inputs

**Source**:
The original material a summary was written from, such as a consultation transcript.
_Avoid_: transcript, input, document (transcript is clinical wording, kept in the clinical profile)

**Summary**:
The AI-written text being checked against its source, such as a clinical note.
_Avoid_: note, output, generation (note is clinical wording, kept in the clinical profile)

**Domain profile**:
What matters in one domain: its prompts, its severity rubric, the words its prompts use for the source and the summary, and its disclaimer sentence, if any.
_Avoid_: config, domain config

**Severity rubric**:
The part of a domain profile that defines how much it matters when a summary leaves out a fact.
_Avoid_: importance guide, ranking guide

## Access

**API key**:
A secret groundline issues to a caller of its API, which the caller presents with each request.
_Avoid_: key (on its own), token, access key, client key

**Anthropic API key**:
The secret groundline itself uses to call Claude. Always called by its full name, so it isn't confused with an API key.
_Avoid_: API key (on its own), key

## Detection

**Detection**:
The work of identifying omissions or commissions in a summary against its source. Omission detection identifies facts the summary leaves out or only partly records. Commission detection identifies claims the source does not support.
_Avoid_: check (as a noun), verification

**Evaluation**:
One execution of an evaluator on a source and summary.
_Avoid_: check (as a noun)

**Evaluator**:
A configured procedure that performs detection, such as omission_all_opus or commission_quick. The omission evaluator is the first, and the commission evaluator is the second.
_Avoid_: metric, scorer, evaluator type, check (as a noun)

**Fact**:
A single point from the source that a complete summary should record, with a quote from the source as its evidence. Its counterpart on the summary side is a claim.
_Avoid_: item

**Omission**:
A fact the summary leaves out or only partly records.
_Avoid_: gap, miss

**Commission**:
A claim in the summary that the source doesn't support, whether it contradicts the source or isn't in it at all. A fact recorded wrongly, such as a wrong dose, is a commission; omission detection may also report the correct fact as partial or absent.
_Avoid_: hallucination, inaccuracy, accuracy error

**Finding**:
One omission or commission, as an evaluator reports it. The term is broader than either on purpose, so a future evaluator that detects both can return both kinds in one list.
_Avoid_: issue (an issue is also a tracker ticket)

**Claim**:
A single checkable point the summary makes, with a quote from the summary as its evidence. Its counterpart on the source side is a fact.
_Avoid_: fact (that is the source side), item

**Statement**:
The fact or the claim that a finding is about.
_Avoid_: item

**Commission verdict**:
How the source fails to support a claim: unsupported (the source doesn't say it) or contradicted (the source says something different). A claim the source supports is not a commission and has no commission verdict.
_Avoid_: support verdict, label, status, result

**Commission confidence**:
How sure the evaluator is that a claim is a commission, from 0 to 1, whether the source contradicts the claim or leaves it unsupported.
_Avoid_: unsupported confidence, not_supported_confidence, probability, score

**Severity**:
How much it would matter if a fact were left out of the summary, or a claim in it were wrong: critical, supporting or peripheral. Facts are graded by the severity rubric, and only critical findings count toward flagging.
_Avoid_: importance, priority

**Verdict**:
The outcome an evaluator reached for one fact or one claim: for a fact, its omission verdict; for a claim, its commission verdict. A finding's verdict is partial or absent for an omission, and unsupported or contradicted for a commission.
_Avoid_: label, status, result

**Omission verdict**:
Whether the summary records a fact: present, partial or absent. A fact judged partial or absent is an omission.
_Avoid_: label, status, result

**Omission confidence**:
How sure the evaluator is that the summary does not fully record a fact, from 0 to 1.
_Avoid_: missing confidence, p_missing, probability, score

**Coverage assessment**:
The record of how the summary covers one fact: its omission verdict, the quote from the summary that shows it, and its omission confidence.
_Avoid_: verdict (that is only the outcome inside it), check, label

**Confidence**:
How sure the evaluator is of a finding, from 0 to 1: its omission confidence for an omission, its commission confidence for a commission.
_Avoid_: probability, score

**Refute**:
A second look at facts judged partial or absent, or at claims judged unsupported or contradicted, which can only clear them, and only with a quote verified in the text that would back them up: the summary for a fact, the source for a claim.
_Avoid_: verify, re-check, appeal

**Refutation**:
The record of what refute decided about one omission or one commission: what it found, and whether it cleared the finding.
_Avoid_: refute entry, appeal

**Aggregate coverage**:
The step that combines an omission run's final coverage assessments into the counts and ratios of what the summary leaves out.
_Avoid_: coverage aggregation, score step, scoring

**Highest critical confidence**:
The highest confidence among a summary's critical findings, with each partial omission's confidence cut in half; 0 if there are none.
_Avoid_: alarm score, risk score

**Threshold for flagging**:
The number, set in advance, at or above which the highest critical confidence flags a summary. It belongs to the evaluator configuration it was calibrated on.
_Avoid_: threshold level, cut-off

**Flagged**:
The outcome for a summary whose highest critical confidence is at or above the threshold for flagging.
_Avoid_: failed, rejected, unsafe

**Flagging**:
The highest critical confidence and the threshold for flagging used, which together explain whether a summary is flagged.
_Avoid_: alarm

**Decide flag**:
The step that calculates the highest critical confidence and applies the threshold for flagging.
_Avoid_: flagging step, alarm step

**Disclaimer**:
What every result says about relying on it: a domain-neutral core, plus the disclaimer sentence a domain profile can add.
_Avoid_: notice, warning (a warning is something to know about one run)

**Disclaimer sentence**:
The one sentence a domain profile adds to the disclaimer, after its first sentence.
_Avoid_: profile sentence

**Omission score**:
A summary's highest critical confidence from omission detection, turned around and rescaled to run from 0 to 1, so that higher is better and a score below 0.5 means the summary is flagged.
_Avoid_: highest critical confidence (that is the number before rescaling), completeness, note score

**Commission score**:
The same rescaled measure, calculated from commission detection's highest critical confidence.
_Avoid_: highest critical confidence, hallucination score, accuracy score

## Evaluators and their configuration

**Pipeline**:
The ordered stages an evaluator runs.
_Avoid_: workflow, chain

**Step**:
A named job with a fixed output type across techniques, such as extract_facts, rank_facts, assess_coverage or refute_omissions.
_Avoid_: phase, role (and stage, which is a step's place in one pipeline)

**Technique**:
One way of doing a step, with the settings it accepts. Techniques for the same step are interchangeable. A change of setting, such as the model or the prompt version, keeps the same technique; a change to the step's code needs a new one.
_Avoid_: implementation, variant, strategy, backend

**Stage**:
One step in a particular pipeline, with its chosen technique and settings, switched on or off.
_Avoid_: step (a step is the job; a stage is its use in one pipeline)

**Evaluator configuration**:
The saved description of an evaluator: its stages with their techniques and settings, and the domain profile it is meant for. It also holds the threshold for flagging.
_Avoid_: spec, pipeline spec, recipe

**Built-in evaluator**:
An evaluator that ships with groundline. Its measured results hold only while nothing that affects detection is changed.
_Avoid_: preset, template, default pipeline

**Matching built-in evaluator**:
The built-in evaluator whose configuration a run used unchanged, if any. A run matches only if nothing that affects detection was changed, including the threshold for flagging; a domain profile's name and its disclaimer sentence don't affect detection.
_Avoid_: validated preset, matched preset, approved pipeline

## When an evaluation can't finish

**Setup error**:
Something about how groundline or a client of it is set up stops it from working, such as an evaluator configuration that can't produce a result, a missing or rejected Anthropic API key, settings that can't be read, or a bad URL, key or option when creating an SDK client. Trying again won't help until the setup is fixed.
_Avoid_: configuration error, config error

**Invalid input**:
A source or summary that can't be checked, such as an empty one.
_Avoid_: bad request, validation error (the API's names for its own rejections)

**Model failure**:
An evaluation stopped because the model couldn't give a usable answer in time: Anthropic's API kept failing, the model declined, its reply stayed unusable, or the time limit ran out. Trying again later may work.
_Avoid_: upstream error, API error (the API is groundline's own)

## Running groundline

**Deployment**:
A running copy of groundline, with its own database and API keys, that serves callers. An organization may run more than one, such as staging and production.
_Avoid_: install, instance, environment, stack (instance and stack name the cloud resources a deployment runs on)

**Deployment name**:
The name that identifies a deployment within an AWS project and names its AWS resources. It can't change once the deployment exists.
_Avoid_: stack name, environment, instance name

**Lifetime**:
Whether a deployment is disposable or lasting. It's chosen once, separately from the access mode.
_Avoid_: kind, type, mode (mode is the access mode)

**Disposable deployment**:
A deployment intended for temporary use, whose data and API keys are discarded when it is removed or its time runs out. It may serve callers beyond its creator; a test deployment is the restricted internal kind.
_Avoid_: staging (a staging deployment lasts)

**Lasting deployment**:
A deployment that keeps running, and keeps its data, API keys, settings and address when it's upgraded, until someone deliberately removes it, such as a team's staging or a customer's production.
_Avoid_: persistent deployment, permanent deployment, production (production is one use of it), public deployment (access mode is a separate choice)

**Test deployment**:
A disposable deployment a developer creates to try one commit, for internal testing only and never for customers, whose application is accessible only from the developer's public IP address. Its server and data are deleted when the developer is done, or at a deadline they can extend.
_Avoid_: test server, dev server, staging (a staging deployment serves callers and lasts)

**Access mode**:
Who may access a deployment's application, whatever its lifetime: restricted limits callers to the developer's public IP address; unrestricted allows callers without an IP restriction.
_Avoid_: deployment mode, network mode

**Upgrade**:
Moving an existing deployment to another commit or to changed settings, keeping its data, API keys and address.
_Avoid_: redeploy, update

**Run**:
One use of a deployment command, such as setting up, upgrading, changing settings or destroying, from its first question to its outcome.
_Avoid_: session, invocation, deploy (a run can also change settings or destroy)

**Run record**:
The file a run leaves behind, saying what was decided, where each answer came from, what was planned and how it ended.
_Avoid_: log (the log is the tools' full output), deploy record, answer file

## Calling groundline

**SDK**:
The separate package a developer installs to call a deployment's API from their own code. It is built from the API's description, so it can't disagree with the API.
_Avoid_: library (that is `groundline-core`, which runs evaluations in-process), API client, wrapper

**Client**:
The one object a developer creates to use the SDK, given a deployment's address and an API key. `groundline-client` is only the SDK's package name; it is not a **Client**.
_Avoid_: connection, session, wrapper

**Translator**:
The part of an evaluation-framework integration that knows the framework's test cases and results: it finds the source and summary in a test case, and states groundline's result as the framework's pass or fail.
_Avoid_: mapper, converter

**Adapter**:
The part of an evaluation-framework integration that talks to the groundline API. It knows nothing about the framework, so it could move to another framework's integration without changes.
_Avoid_: wrapper, connector

**Model client**:
What a caller of the library can pass to make the model calls itself, in place of groundline's own calls to Claude with an Anthropic API key. A fake one lets an app's tests run evaluations without paying for them.
_Avoid_: client (on its own), custom client
