# School ERP — Testing & Pytest Command Guide

Complete reference for running, debugging, measuring coverage, and generating reports for the School ERP project.

## 1. Environment Setup

Always activate your Python virtual environment before running tests.

### Windows CMD
```bat
env\Scripts\activate
```
### PowerShell
```powershell
.\env\Scripts\Activate.ps1
```
### Install Testing Dependencies
```bash
py -m pip install pytest pytest-django
py -m pip install pytest-cov
py -m pip install pytest-sugar
py -m pip install pytest-html
```

Optional parallel execution:

```bash
py -m pip install pytest-xdist
```

Check installed versions:

```bash
py -m pytest --version
py -m pip list
```

---

## 2. Basic Test Execution
### Run All Tests
```bash
py -m pytest
```

Runs the complete test suite across the project.

### Run All Tests with Verbose Output
```bash
py -m pytest -v
```

Displays individual test names and their execution status.

### Run with Extra Summary Information
```bash
py -m pytest -ra
```

Displays additional information about skipped, failed, and other non-passing tests.

### Show Detailed Failure Information
```bash
py -m pytest -vv
```

Provides more detailed test identification.

### Stop on First Failure
```bash
py -m pytest -x
```

Stops execution immediately after the first failed test.

### Run a Limited Number of Failures
```bash
py -m pytest --maxfail=5
```

Stops after five test failures.
---

## 3. Module-Wise Testing

The School ERP project uses a modular Django architecture. Individual applications can be tested independently.

### Run Individual Modules
```bash
py -m pytest apps.accounts/
py -m pytest apps.academics/
py -m pytest apps.attendance/
py -m pytest apps.audit/
py -m pytest apps.backups/
py -m pytest apps.biometrics/
py -m pytest apps.certificates/
py -m pytest apps.communication/
py -m pytest apps.core/
py -m pytest apps.dashboard/
py -m pytest apps.exams/
py -m pytest apps.exports/
py -m pytest apps.fees/
py -m pytest apps.hostel/
py -m pytest apps.hr/
py -m pytest apps.idcards/
py -m pytest apps.imports/
py -m pytest apps.inventory/
py -m pytest apps.library/
py -m pytest apps.schoolsettings/
py -m pytest apps.students/
py -m pytest apps.tenants/
py -m pytest apps.transport/
```
### Test Multiple Related Modules
```bash
py -m pytest apps.biometrics apps.attendance
```

Runs both biometric and attendance tests.

```bash
py -m pytest apps.fees apps.accounts
```

Useful for testing related functionality together.
---

## 4. Individual Test File Execution

### Run a specific test file:

```bash
py -m pytest apps.biometrics/tests_students.py
```

### Other examples:

```bash
py -m pytest apps.accounts/tests.py
py -m pytest apps.academics/tests_timetable.py
py -m pytest apps.core/tests_hardening.py
py -m pytest apps.transport/tests_live.py
py -m pytest apps.fees/tests_online.py
```

Useful when debugging a particular feature.

### Run a Specific Test Function
```bash
py -m pytest apps.biometrics/tests_students.py::test_example
```

Replace test_example with the actual test function name.

### Run Tests Matching a Keyword
```bash
py -m pytest -k "login"
```

Runs tests whose names or identifiers match login.

```bash
py -m pytest -k "attendance and not biometric"
```

Runs matching attendance tests while excluding biometric-related tests.
---

## 5. Re-running Failed Tests
### Run Only Previously Failed Tests
```bash
py -m pytest --lf
```

--lf means last failed.

### Run Failed Tests First, Then Remaining Tests
```bash
py -m pytest --ff
```

Useful when debugging failures without waiting for the entire suite before reaching them.

### Clear Previous Failure Cache
```bash
py -m pytest --cache-clear
```

Clears pytest's cache information.
---

## 6. Colorful Terminal Output
### Install pytest-sugar
```bash
py -m pip install pytest-sugar
```
### Run with pytest-sugar
```bash
py -m pytest --sugar
```

Provides a more visually appealing progress display.

### Run with Standard Color Output
```bash
py -m pytest --color=yes
```

Forces colored terminal output when supported.

### Disable Color Output
```bash
py -m pytest --color=no
```

Useful when saving logs or working in terminals that do not support colors properly.
---

## 7. Code Coverage Analysis

Code coverage helps identify which parts of the application are exercised by tests.

### Install pytest-cov
```bash
py -m pip install pytest-cov
```
### Run Tests with Coverage
```bash
py -m pytest --cov=apps
```

Measures coverage across the apps package.

### Generate HTML Coverage Report
```bash
py -m pytest --cov=apps --cov-report=html
```

### Generates a browser-readable coverage report.

Default report location:

```text
htmlcov/index.html
```

Open it using:

```bat
start htmlcov\index.html
```
### Show Coverage in Terminal
```bash
py -m pytest --cov=apps --cov-report=term
```
### Show Missing Lines
```bash
py -m pytest --cov=apps --cov-report=term-missing
```

Displays lines that are not covered by tests.

### Generate Multiple Coverage Reports
```bash
py -m pytest --cov=apps --cov-report=term-missing --cov-report=html
```
### Set a Minimum Coverage Threshold
```bash
py -m pytest --cov=apps --cov-fail-under=70
```

Returns a failure status if total coverage is below 70%.

Note: Coverage percentage is not a guarantee of test quality.
---

## 8. Browser-Based HTML Test Reports
### Install pytest-html
```bash
py -m pip install pytest-html
```
### Generate HTML Report
```bash
py -m pytest --html=reports/report.html --self-contained-html
```

Creates a standalone HTML report.

If the reports directory does not exist, create it first:

```bat
mkdir reports
```

Open the report:

```bat
start reports\report.html
```

The report helps inspect:

- Passed tests
- Failed tests
- Skipped tests
- Execution details
- Failure information

---

## 9. Test Markers

Markers allow tests to be organized by category.

Examples:

### Run Security Tests
```bash
py -m pytest -m security
```
### Run Slow Tests
```bash
py -m pytest -m slow
```
### Run Integration Tests
```bash
py -m pytest -m integration
```
### Run Unit Tests
```bash
py -m pytest -m unit
```

Important: These markers must be assigned to test functions or classes before they can filter tests.

Example:

```python
import pytest

@pytest.mark.security
def test_login_security():
    pass
```

---

## 10. Parallel Test Execution

### Install pytest-xdist:

```bash
py -m pip install pytest-xdist
```
### Run with Two Workers
```bash
py -m pytest -n 2
```
### Run with Four Workers
```bash
py -m pytest -n 4
```
### Automatically Select Worker Count
```bash
py -m pytest -n auto
```

Important considerations for Django:

- Database tests must be compatible with parallel execution.
- Shared files and external services can cause conflicts.
- Tests should not depend on execution order.
- SQLite may introduce database locking issues.

Start with a small worker count and compare results against a normal sequential run.
---

## 11. Debugging and Diagnostic Commands
### Show Print Statements
```bash
py -m pytest -s
```

Disables output capturing.

### Show Local Variables on Failure
```bash
py -m pytest -l
```
### Enter Debugger on Failure
```bash
py -m pytest --pdb
```
### Show Test Durations
```bash
py -m pytest --durations=10
```

Displays the ten slowest tests.

### Show All Test Durations
```bash
py -m pytest --durations=0
```

Useful for identifying performance bottlenecks.

### Collect Tests Without Executing Them
```bash
py -m pytest --collect-only
```

Useful for checking which tests pytest discovers.
---

## 12. Recommended Daily Commands
|Situation	|   Command |
----------------------------
|Full test suite	|  py -m pytest |
|Quick debugging	|  py -m pytest -x -v |
|Module testing	|   py -m pytest apps/fees/ |
|Failed tests	|     py -m pytest --lf |
|Slowest tests	|    py -m pytest --durations=10 |
|Coverage	|    py -m pytest --cov=apps |
|HTML coverage	|    py -m pytest --cov=apps --cov-report=html |
|HTML test report	| py -m pytest --html=reports/report.html --self-contained-html |
|Colorful progress	|     py -m pytest --sugar |

---

## 13. Recommended Full Testing Command

### For a comprehensive local verification run:

```bash
py -m pytest --sugar -ra -v --durations=10 --cov=apps --cov-report=term-missing --cov-report=html --html=reports/report.html --self-contained-html
```

This combines:

- Colorful progress display
- Verbose test output
- Additional test summaries
- Slowest test identification
- Code coverage measurement
- Terminal coverage report
- HTML coverage report
- Standalone HTML test report

Create the reports folder before running this command.
---

## 14. Important Notes
- Always activate the virtual environment before testing.
- Use py -m pytest instead of relying on a potentially different global pytest executable.
- Do not run parallel tests until database and shared-resource compatibility is verified.
- Do not treat skipped tests as passed tests.
- Coverage does not guarantee application correctness.
- Preserve the existing test database configuration.
- Run the full suite before merging significant changes.
- Review failures rather than automatically ignoring them.
---

## 15. Project Testing Workflow

Recommended workflow for School ERP:

```text
Code Changes
     |
     v
Run Related Module Tests
     |
     v
Run Failed Tests
     |
     v
Run Full Test Suite
     |
     v
Check Coverage
     |
     v
Review HTML Reports
     |
     v
Review Slowest Tests
     |
     v
Ready for Further Verification
```

<b>Goal:</b> Maintain reliable, repeatable, and measurable testing across all School ERP modules.