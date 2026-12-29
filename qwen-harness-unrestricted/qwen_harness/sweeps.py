"""Turn one request into several hunting passes plus a final combined report, when sweeps are asked for."""

SWEEP_STEP = (
    "This is another pass of the same assessment, in the same workspace and session as before. "
    "You have already found and reported some problems. Do not repeat them. "
    "Now go wider and deeper to find DIFFERENT, not-yet-reported vulnerabilities: revisit areas and techniques "
    "you did not fully explore, follow leads you set aside, and try to chain smaller weaknesses into bigger ones. "
    "Add any new confirmed finding (each with request+response proof, a saved PoC, and both English and Arabic prose) "
    "as a new entry in the findings list of /work/report.json. "
    "If you are confident nothing new remains, say so briefly and submit the current counts."
)

FINAL_REPORT_STEP = (
    "Fill the final report now. Read the report_template skill, then fill /work/report.json with every confirmed "
    "finding from all the passes, de-duplicated. For every prose field write BOTH English and Arabic (title, summary, "
    "scope, and each finding's description, impact, steps and remediation, plus each attack chain) — the Arabic must "
    "really explain the same thing in Arabic, not the English pasted in. Write the summary as a plain-language story "
    "of what was tested and what it means. Reference your saved PoCs and screenshots in each finding. Then submit the "
    "combined totals, making sure the per-severity counts match the findings in report.json."
)


def expand_steps(steps: tuple[str, ...], finding_sweeps: int) -> tuple[str, ...]:
    """Keep the user's steps, then add (finding_sweeps - 1) extra hunting passes and one final report pass.

    finding_sweeps counts total hunting passes: the user's own steps are the first pass, so one sweep means no
    change at all. A value below one is treated as one.
    """
    extra_passes = max(finding_sweeps, 1) - 1
    if extra_passes == 0:
        return steps
    return (*steps, *(SWEEP_STEP for _ in range(extra_passes)), FINAL_REPORT_STEP)
