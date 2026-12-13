// Load the sample catalog and policy excerpts with the app itself.
// Keep a single source for the JS and Python editions.
import orders from './public/orders.json'
import passages from './public/policies/index.json'
export default {
  define: {
    SAMPLE_ORDERS: JSON.stringify(orders),
    POLICY_EXCERPTS: JSON.stringify(passages),
  },
}
