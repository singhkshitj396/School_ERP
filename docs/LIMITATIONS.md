# Payroll limitations (current)
- Sunday is the fixed weekly off. Weekly offs are not configurable.
- Salary is Basic + one lump "Allowances" amount. There are no separate HRA, DA or TA lines.
- No statutory deductions: PF, ESI, TDS and professional tax are not calculated.
- No half-day leave (leave is whole days only).
- No mid-month salary changes: a payslip uses the salary values on the profile at generation time.
- No bank transfer file and no server-side payslip PDF (use browser Print / Save as PDF).

# Known limits
- Fixed English wording. The text is a common format, not one prescribed by any board. Tell me the exact wording or a sample your school uses and I'll match it, including Hindi.
- A TC does not change the student's status. Use Change status on the student; the two steps stay separate on purpose.
- Errors can't be edited. Revoke and reissue; the serial numbers are never reused.
- The principal's name and signature are a blank line. Printing prints the principal role title, not a stored signature image.
- Frozen details include the class at issue. If a student's class changes later, the older certificate keeps the class at the time.
- The Principal role has the permissions by default. Other staff (a clerk, for example) need a custom role with certificates.view and certificates.issue.

## Payroll (updated)
- Salary has Basic, HRA, DA, TA, other allowances, fixed deductions, TDS (typed amount) and professional tax (typed amount).
- PF and ESI are calculated per person when ticked, with rates and ceilings editable under Payroll settings. Check them with your accountant. They changed in 2026.
- Weekly offs are configurable. Half-day leave is supported for a single date.
- Pay changes can start on a date. Payslips pay each working day at the pay valid on that day.
- Not supported: TDS calculation, state professional-tax slabs, PF/ESI challan files, bank transfer files, server-made payslip PDFs (use the browser's Save as PDF).