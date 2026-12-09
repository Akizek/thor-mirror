# Code signing

Windows SmartScreen and some antivirus engines warn about programs that are not
signed. Thor Mirror's build (GitHub Actions) is ready to sign `ThorMirror.exe` and
the installer, but **nothing is signed until a signing service is set up**: without
it, the build works as before.

## The options

| Option | Cost | Who can get it | Notes |
|---|---|---|---|
| **SignPath Foundation** | Free | Open-source projects (OSI licence such as MIT), public repository, already released, actively maintained | Certificate issued to *SignPath Foundation*. Each Release is approved by hand on signpath.io. Needs a code signing policy on the project page (this file can serve). |
| **Azure Artifact Signing** (formerly Trusted Signing) | About 10 USD / month (Basic) | Individuals: USA and Canada only. Organisations (registered company): also EU and UK | Certificate in your own name. Microsoft checks your identity. |
| Classic certificate (OV / EV) | About 200–500 USD / year | Anyone, after identity checks | Since 2023 the key must live on a hardware token or a cloud HSM, which makes it awkward on GitHub Actions. |

A self-made (self-signed) certificate does not help: Windows does not trust it.

Signing removes "Unknown publisher", but SmartScreen still needs some reputation
(downloads over time) before it stops warning completely.

## Set up SignPath (free, recommended once the repository is public)

1. Make the repository public and publish a Release.
2. Apply at <https://signpath.org> (free for open source).
3. In SignPath, create the project with two artifact configurations named `exe`
   (a single PE file) and `setup` (a single PE file), and a signing policy.
4. In GitHub: *Settings > Secrets and variables > Actions*:
   - secret `SIGNPATH_API_TOKEN`
   - variables `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_POLICY_SLUG`
5. The next build signs both files (after your approval on signpath.io).

## Set up Azure Artifact Signing

1. Create an Artifact Signing account and a certificate profile in Azure, pass the
   identity validation.
2. Create an app registration with the *Artifact Signing Certificate Profile Signer* role.
3. In GitHub: secrets `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`,
   and variables `AZURE_SIGNING_ENDPOINT` (for example `https://weu.codesigning.azure.net/`),
   `AZURE_SIGNING_ACCOUNT`, `AZURE_CERTIFICATE_PROFILE`.

## Code signing policy

- Only files built by this repository's GitHub Actions workflow from its own source
  code are signed: `ThorMirror.exe` and `ThorMirror-Setup-vX.Y.Z.exe`.
- Third-party files shipped with Thor Mirror (adb, Python libraries) keep their own
  signatures or stay unsigned; they are never signed with this project's certificate.
- Committer and approver: Akizek (repository owner).
- Thor Mirror collects no data. It only contacts GitHub to check for a new version.
