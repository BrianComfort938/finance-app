# Working fund phone app

The page missionaries and office staff use to record working fund transactions. The Finance App picks them up in
**Working fund > Review**.

- `public/` is the page, styled after GitHub Primer. `api/` is the small service that saves to MongoDB.
- It came from the `working-fund` repo, which stays as it is and keeps running. Both save to the same database in the
  same format, so they can be used side by side. A fix to one has to be copied to the other.

## Putting it online

1. On Vercel, **Add New > Project** and import `finance-app`.
2. Set **Root Directory** to `phone`.
3. Add the environment variable `MONGODB_URI`, the same value the current phone app's project has. `MONGODB_DB` is
   optional and defaults to `workingfund`.
4. Deploy. The page and its API share one address.

A phone keeps its unsent transactions, presets, signatures and Wave balance per web address. Before a phone moves to
the new address, open the old one with a connection and check that nothing is waiting to sync.
