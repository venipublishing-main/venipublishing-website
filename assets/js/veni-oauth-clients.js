// Public registration for the primary Veni Account project.
window.VENI_OAUTH_ALLOWED_CLIENTS = Object.freeze([{
  app: "reserve-staging",
  clientId: "708f2b73-1c2c-4565-bf94-4325c4af0d31",
  label: "Veni Reserve staging",
  redirectUris: ["https://vf-reserve-stg.veni-reserve.workers.dev/auth/veni/callback"],
  allowedScopes: ["email"]
}, {
  "app": "performance-staging",
  "clientId": "9dbce65d-07db-4d68-badf-43d5fcf5d4a4",
  "label": "Veni Performance staging",
  "redirectUris": [
    "https://vf-performance-stg.veni-reserve.workers.dev/auth/veni/callback"
  ],
  "allowedScopes": [
    "email"
  ]
}]);
