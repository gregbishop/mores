import assert from 'node:assert/strict';
import test from 'node:test';
import { householdTradeoff } from '../web/stories.js';

test('recorded food estimates and chosen alternative are displayed without inventing a forecast', () => {
  const evidence = { model: 'competing-goals-v1', chosen: 'wait', children: 2, costs: ['Return is postponed.'],
    food_basis: 'Not a harvest forecast.', options: [
      { action: 'return', feasible: true, food: { observed: true, adequacy: .78 }, nearby_contacts: 1 },
      { action: 'stay', feasible: true, food: { observed: false, adequacy: 1 }, nearby_contacts: 3 },
    ] };
  const result = householdTradeoff({ detail: { tradeoff: evidence } });
  assert.equal(result.options[0].food, '78% of annual need');
  assert.equal(result.options[0].chosen, false);
  assert.equal(result.options[1].chosen, true);
  assert.equal(result.options[1].food, 'Food unknown');
  assert.equal(result.basis, 'Not a harvest forecast.');
  assert.deepEqual(result.costs, ['Return is postponed.']);
  assert.equal(householdTradeoff({ detail: {} }), null);
  assert.throws(() => householdTradeoff({ detail: { tradeoff: { ...evidence, options: [] } } }), /incomplete/);
});

test('an unresolved wait at an unsafe host is not presented as choosing to stay there', () => {
  const result = householdTradeoff({ detail: { tradeoff: {
    model:'competing-goals-v1', chosen:'wait', costs:['Returning is postponed.'], children:0,
    options:[
      {action:'return', feasible:false, food:{observed:true, adequacy:.2}, nearby_contacts:0},
      {action:'stay', feasible:false, food:{observed:true, adequacy:.3}, nearby_contacts:0},
    ],
  } } });
  assert.equal(result.options.some(option => option.chosen), false);
  assert.match(result.unresolved, /Further refuge/);
});
