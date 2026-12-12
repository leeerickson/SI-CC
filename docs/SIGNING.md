# Code signing

The GitHub Actions build signs the SI Caption Studio programs (portable and installed) and the installer with **Azure Artifact Signing**, using the StreamingIdiot
account and the same app registration as StreamScope. Nothing secret is stored in this repository: the
workflow signs in to Azure with GitHub's OIDC token, and Azure accepts that token only from this repository's
`signing` environment.

Pull requests are built but not signed.

## One-time setup in Azure

Azure has to be told to trust this repository once. Open Azure Cloud Shell (Bash) at https://shell.azure.com,
signed in as the owner of the StreamingIdiot signing account, and run:

```bash
APP_ID=1cd4d038-65ba-4cba-80b1-7e37b579ea1a   # "StreamScope GitHub signing"
for S in "repo:leeerickson/SI-CC:environment:signing" "repo:leeerickson@65357223/SI-CC@1486195311:environment:signing"; do
  N="github-$(echo "$S" | md5sum | cut -c1-12)"
  az ad app federated-credential create --id $APP_ID --parameters \
    "{\"name\":\"$N\",\"issuer\":\"https://token.actions.githubusercontent.com\",\"subject\":\"$S\",\"audiences\":[\"api://AzureADTokenExchange\"]}"
done
```

(Both subject formats are added because GitHub can send either one.) Until this is done the Azure sign-in
step fails, the build carries on unsigned, and the run shows a warning.

## Checking a signed file

On Windows: right-click the file > Properties > Digital Signatures, or in PowerShell
`Get-AuthenticodeSignature <file>`. Each run also writes the signature status to its summary.
