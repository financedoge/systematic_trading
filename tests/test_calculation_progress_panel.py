from pathlib import Path
import json
import re
import shutil
import subprocess

import pytest

from systematic_trading.web.calculation_progress_panel import CALCULATION_PROGRESS_HTML
from systematic_trading.web.operator import _strategy_portal_html
from systematic_trading.web.platform import _platform_health_portal_html


@pytest.mark.parametrize('render', [_strategy_portal_html, _platform_health_portal_html])
def test_calculation_progress_visible_in_strategy_and_system_pages(render):
    html = render()
    assert html.count('id="calculation-progress"') == 1
    assert html.count('id="calculation-progress-script"') == 1
    assert '/api/v1/analytics/status' in html
    assert html.index('id="calculation-progress"') < html.index('</main>')
    assert 'Counts show completed work, not time remaining' in html


def test_calculation_panel_progress_wait_failure_and_polling():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for UI behavior checks')
    result = subprocess.run([node, str(Path(__file__).with_name('calculation_progress_checks.cjs'))],
        input=CALCULATION_PROGRESS_HTML, text=True, encoding='utf8', capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_progress_panel_does_not_break_composed_page_scripts():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for UI behavior checks')
    scripts = [script for render in (_strategy_portal_html, _platform_health_portal_html)
               for script in re.findall(r'<script[^>]*>(.*?)</script>', render(), re.DOTALL)]
    result = subprocess.run([node, '-e',
        "for (const script of JSON.parse(require('node:fs').readFileSync(0,'utf8'))) new (require('node:vm').Script)(script);"],
        input=json.dumps(scripts), text=True, encoding='utf8', capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
