"""Check the explicitly unpublished reader preview with real browser interactions."""
import argparse
import json
from pathlib import Path
from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--url',default='http://localhost:8767')
    args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    proof={'preview_only':True,'errors':[],'screenshots':[]}
    with sync_playwright() as pw:
        browser=pw.chromium.launch();page=browser.new_page(viewport={'width':1440,'height':1050})
        page.on('pageerror',lambda e:proof['errors'].append(str(e)))
        page.goto(args.url,wait_until='networkidle')
        page.wait_for_function('window.previewReady===true')
        expect(page.locator('#life-dialog')).to_contain_text('UNPUBLISHED PREVIEW')
        select=page.get_by_label('Person whose knowledge to show');expect(select).to_be_visible()
        options=select.locator('option').count();assert options>0
        section=page.locator('#life-knowledge');record=section.locator('.life-record .life-record').first
        record.evaluate('(e)=>e.open=true');record.scroll_into_view_if_needed()
        expect(record).to_contain_text('Belief:');expect(record).to_contain_text('Recorded fact')
        for name,width,height in [('knowledge-desktop',1440,1050),('knowledge-mobile',414,896)]:
            page.set_viewport_size({'width':width,'height':height});record.scroll_into_view_if_needed()
            assert page.locator('#life-content').evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
            path=args.out/(name+'.png');page.screenshot(path=str(path));proof['screenshots'].append(str(path))
        source=record.locator('button.why-event').first
        ident=source.get_attribute('data-event-id');source.click()
        expect(page.locator('#why-content')).to_be_visible()
        expect(page.locator('#why-citation')).to_contain_text('Event '+ident)
        expect(page.locator('#why-notes')).to_contain_text('Unpublished preview')
        path=args.out/'knowledge-source-mobile.png';page.screenshot(path=str(path));proof['screenshots'].append(str(path))
        proof.update(people_in_selected_settlement=options,source_event=ident)
        assert not proof['errors'],proof['errors']
        browser.close()
    proof['passed']=True;(args.out/'verification.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof))


if __name__=='__main__':main()
