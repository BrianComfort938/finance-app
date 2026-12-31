// On GitHub Pages the page uses the live service. Anywhere else (a test copy, or a Vercel project of its own)
// it uses the service at its own address, so a test copy never writes to the real data.
window.WORKINGFUND_CONFIG = {
  API_BASE_URL: location.hostname === "briancomfort938.github.io" ? "https://working-fund.vercel.app/api" : "/api",
  CURRENCY: "XOF",
  CURRENCY_DECIMALS: 0
};
