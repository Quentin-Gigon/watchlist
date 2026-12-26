# Security

Please report security problems privately: open the Security tab of this repository and choose "Report a vulnerability". Do not write a public issue. The latest version is the one that gets fixes.

## What Watchlist does

- It only listens on your own computer. It refuses to listen on any other address without a password.
- It checks where every request comes from, so other websites cannot read or change your list. It only answers to its own names and those you allow.
- A password is stored as a salted hash (PBKDF2). After five wrong attempts it makes everyone wait.
- Titles, descriptions, imported files and everything Claude writes are treated as plain text. A strict content security policy stops scripts from elsewhere.
- Uploads are limited in size, also after unpacking.
- The data folder can only be opened by your own account.

## What it does not do

- It does not encrypt the connection. Use Tailscale or a proxy with HTTPS outside a network you trust.
- It has one password and one list. Everyone who can sign in can change everything.
- Without a password, every program and every account on the same computer can open it.
