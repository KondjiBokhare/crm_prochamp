import test from 'node:test';
import assert from 'node:assert/strict';
import {customerShipmentSummary} from './customerShipmentSummary.js';
const shipment={carrier:'Test courier',tracking_number:'AWB-1',status:'OUT_FOR_DELIVERY'};
test('customer receives tracking and correct delivery status only for compatible order state',()=>{
 const s=customerShipmentSummary('SHIPPED',shipment);assert.equal(s.status,'OUT_FOR_DELIVERY');assert.match(s.message,/AWB-1/);assert.equal(customerShipmentSummary('PROCESSING',shipment),null);
 assert.equal(customerShipmentSummary('SHIPPED',{...shipment,status:'DELIVERED'}),null);assert.equal(customerShipmentSummary('DELIVERED',{...shipment,status:'DELIVERED'}).status,'DELIVERED');
});
test('exception does not claim delivery or cancellation',()=>{const s=customerShipmentSummary('SHIPPED',{...shipment,status:'EXCEPTION'});assert.equal(s.status,'EXCEPTION');assert.match(s.message,/Contact support/);assert.equal(customerShipmentSummary('SHIPPED',{...shipment,status:'UNKNOWN'}),null);});
