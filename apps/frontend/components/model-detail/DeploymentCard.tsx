'use client'

/**
 * Whether a model is a live prediction endpoint, on its detail page, with the
 * action that frees one of the plan's live-model places. A tenant at the limit is
 * told to undeploy a model; this is where they can, for any model, not only the one
 * the workflow has open. Deploying stays on the Deploy stage.
 */
import { useState } from 'react'
import Link from 'next/link'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { undeployModel } from '@/lib/services/deployment'

type Props = { modelId: string; isDeployed: boolean }

/** The undeploy request, its failure kept as a sentence for the card. */
async function undeploy(modelId: string): Promise<string | null> {
  try {
    await undeployModel(modelId)
    return null
  } catch {
    return 'The model could not be undeployed. Try again.'
  }
}

export function DeploymentCard({ modelId, isDeployed }: Props) {
  const [deployed, setDeployed] = useState(isDeployed)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  const onUndeploy = async () => {
    setBusy(true)
    const failure = await undeploy(modelId)
    setProblem(failure)
    setDeployed(failure !== null)
    setBusy(false)
  }

  const body = {
    true: (
      <>
        <p className="text-sm">
          Deployed. Its prediction endpoint answers while it is within your plan&apos;s live
          models, counted in the order they were deployed.
        </p>
        <Button variant="outline" size="sm" onClick={onUndeploy} disabled={busy}>
          Undeploy model
        </Button>
      </>
    ),
    false: (
      <p className="text-sm text-muted-foreground">
        Not deployed. Deploy it from the Deploy stage to get a prediction endpoint.
      </p>
    ),
  }[String(deployed) as 'true' | 'false']

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm font-medium text-muted-foreground">Deployment</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {body}
        {[problem].filter((text) => text !== null).map((text) => (
          <p key={text} role="alert" className="text-sm text-destructive">
            {text}
          </p>
        ))}
        <p className="text-xs text-muted-foreground">
          Each plan serves a number of live models at once; see{' '}
          <Link href="/pricing" className="text-primary hover:underline">
            Pricing
          </Link>
          .
        </p>
      </CardContent>
    </Card>
  )
}
