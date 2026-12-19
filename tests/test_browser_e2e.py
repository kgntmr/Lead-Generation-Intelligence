import os
import pytest
from playwright.sync_api import sync_playwright,expect

@pytest.mark.e2e
def test_real_browser_dossier_and_disconnect(browser_server,auth,seeded):
    with sync_playwright() as pw:
        options={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):options['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**options);page=browser.new_page();page.goto(browser_server+"/research")
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'))
        page.get_by_role('button',name='Connect',exact=True).click()
        expect(page.get_by_text('Synthetic Industrial Foods Ltd',exact=True)).to_be_visible()
        page.get_by_label('Company search').fill('food warehouse');page.get_by_role('button',name='Search',exact=True).click()
        expect(page.locator('#accounts tr')).to_have_count(1)
        page.get_by_role('button',name='View',exact=True).click()
        expect(page.get_by_text('Qualification: provisional')).to_be_visible()
        expect(page.locator('#signals')).to_contain_text('expansion')
        expect(page.locator('#graph')).to_contain_text('evidence')
        assert page.evaluate('localStorage.length + sessionStorage.length')==0
        page.get_by_role('button',name='Disconnect',exact=True).click();expect(page.locator('#dossier')).to_be_empty();expect(page.locator('#accounts')).to_be_empty()
        browser.close()
