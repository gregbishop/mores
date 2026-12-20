"""Read an existing relationship census in the live desktop/mobile Workshop."""
import argparse
import json
from pathlib import Path
from urllib.parse import quote, urlparse

from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job',required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--url',default='http://localhost:8766')
    args=parser.parse_args()
    assert urlparse(args.url).hostname in ('localhost','127.0.0.1')
    args.out.mkdir(parents=True,exist_ok=True)
    proof={'job':args.job,'status':'started','errors':[],'blocked_mutations':[],'screenshots':[]}
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        page=browser.new_page(viewport={'width':1440,'height':1050})
        page.on('pageerror',lambda error:proof['errors'].append(str(error)))
        def guard(route):
            request=route.request
            if request.method not in ('GET','HEAD') and urlparse(request.url).path!='/api/workshop/preview':
                proof['blocked_mutations'].append(request.method+' '+urlparse(request.url).path);route.abort()
            else:route.continue_()
        def read(path):
            response=page.request.get(args.url+path)
            assert response.ok,(response.status,path)
            return response.json()
        def draft():
            return page.evaluate("""() => ({name:document.getElementById('run-name').value,
                fields:[...document.querySelectorAll('#settings-form input,#settings-form select')].map(e=>[e.id,e.value,e.checked]),
                map:document.getElementById('world-map').toDataURL()})""")
        def screenshot(name):
            path=args.out/(name+'.png');page.screenshot(path=str(path));proof['screenshots'].append(str(path))
        page.route('**/api/workshop/**',guard)
        try:
            page.goto(args.url+'/world.html',wait_until='networkidle')
            expect(page.locator('#map-loading')).to_be_hidden(timeout=60000)
            catalog=read('/api/workshop')
            assert catalog['settings']['life.relationships_enabled'] is True
            before=draft()
            endpoint=f'/api/workshop/jobs/{quote(args.job,safe="")}/life'
            data=read(endpoint);assert data['available']
            choices=[(place,person) for place in data['map']['life']['settlements']
                     for person in place.get('relationships',[]) if any(tie.get('memories') for tie in person['connections'])]
            assert choices,'No saved personal memories at the final census'
            place,person=max(choices,key=lambda pair:sum(len(t.get('memories',[])) for t in pair[1]['connections']))
            page.locator('#open-library').click()
            expect(page.locator('#refresh-library')).to_be_enabled()
            page.locator('[data-library-tab="jobs"]').click();page.locator('#library-search').fill(args.job)
            card=page.locator('#library-items .library-card');expect(card).to_have_count(1)
            opener=card.get_by_role('button',name='People & obligations',exact=True);opener.click()
            expect(page.locator('#life-content')).to_be_visible(timeout=60000)
            page.locator('#life-settlement').select_option(str(place['id']))
            select=page.get_by_label('Person whose relationships to show')
            select.select_option(person['id'])
            section=page.locator('#life-relationships');expect(section).to_contain_text(person['label'])
            page.locator('#life-content').evaluate('''element=>{
                const section=element.querySelector('#life-relationships');
                element.scrollTop+=section.getBoundingClientRect().top-element.getBoundingClientRect().top;
            }''')
            expect(select).to_be_in_viewport();screenshot('relationships-picker-desktop')
            relation=next(tie for tie in person['connections'] if tie.get('memories'))
            connection=section.locator('.life-record').filter(has=page.locator('summary strong',has_text=relation['label'])).last
            connection.evaluate('(element)=>element.open=true')
            connection.scroll_into_view_if_needed()
            expect(connection).to_contain_text('Trust');expect(connection).to_contain_text('Remembered events')
            screenshot('relationships-desktop')
            memory=relation['memories'][0]
            source=memory['event'];assert source and source['citation']['run_id']
            button=connection.locator(f'.why-event[data-event-id="{source["event_id"]}"]').last
            button.evaluate('(element)=>{for(let p=element.parentElement;p;p=p.parentElement)if(p.tagName==="DETAILS")p.open=true;}')
            button.click()
            expect(page.locator('#why-content')).to_be_visible(timeout=60000)
            expect(page.locator('#why-event')).to_have_text(source['text'])
            explanation=read(f'/api/workshop/jobs/{quote(args.job,safe="")}/events/{source["event_id"]}/why')
            assert explanation['event']['citation']==source['citation']
            assert any(row.get('unit')=='model index' for row in explanation['mechanisms'])
            screenshot('personal-memory-source-desktop')
            page.locator('[data-close="why-dialog"]').click();expect(button).to_be_focused()
            page.set_viewport_size({'width':390,'height':844})
            connection.scroll_into_view_if_needed()
            assert page.locator('#life-content').evaluate('(element)=>element.scrollWidth<=element.clientWidth+1')
            assert page.locator('[data-close="life-dialog"]').bounding_box()['y']>=0
            screenshot('relationships-mobile')
            button.click();expect(page.locator('#why-content')).to_be_visible(timeout=60000)
            expect(page.locator('#why-event')).to_have_text(source['text'])
            screenshot('personal-memory-source-mobile');page.locator('[data-close="why-dialog"]').click()
            page.locator('#life-year').select_option('0')
            expect(page.locator('#life-caption')).to_have_text('Recorded people & obligations · year 0')
            expect(page.locator('#life-relationships-records')).to_have_text('No personal ties have been recorded here yet.')
            page.set_viewport_size({'width':1440,'height':1050})
            page.locator('[data-close="life-dialog"]').click();expect(opener).to_be_focused()
            page.wait_for_function('(expected)=>document.getElementById("world-map").toDataURL()===expected',arg=before['map'])
            assert draft()==before
            assert not proof['errors'] and not proof['blocked_mutations']
            proof.update(status='complete',person=person['label'],settlement=place['name'],year=data['recorded_year'],
                         source=source['citation'],draft_preserved=True,year_zero_empty=True,mobile_fits=True)
        except Exception as error:
            proof.update(status='failed',failure=str(error));screenshot('failure');raise
        finally:
            (args.out/'verification.json').write_text(json.dumps(proof,indent=2)+'\n')
            print(json.dumps(proof));browser.close()


if __name__=='__main__':main()
