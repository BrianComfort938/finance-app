# Working fund phone app

The page missionaries and office staff use to record working fund transactions. The Finance App picks them up in
**Working fund > Review**.

- `public/` is the page, styled after GitHub Primer. `api/` is the small service that saves to MongoDB.
- It came from the `working-fund` repo, which stays as it is and keeps running. Both save to the same database in the
  same format, so they can be used side by side. A fix to one has to be copied to the other.

## Where it runs

- The page: https://briancomfort938.github.io/finance-app/. A change to `public/` on main goes online by itself
  (`.github/workflows/phone.yml`).
- The service: `working-fund.vercel.app`, deployed from the `working-fund` repo. A change to `api/` here does nothing
  until it is copied there. The database address is kept in that Vercel project and never in either repo.

Both pages share one web address, so a phone sees the same presets, signatures, Wave balance and unsent transactions
in either of them.
