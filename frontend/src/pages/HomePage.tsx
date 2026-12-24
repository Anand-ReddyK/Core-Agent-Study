import { useState } from 'react'
import type { SubjectResponse } from '../api/types'
import { HomeHub } from '../components/HomeHub'
import { SubjectCreatorModal } from '../features/subjects/SubjectCreatorModal'
import { navigate } from '../lib/router'

interface HomePageProps {
  subjects: SubjectResponse[]
  loading: boolean
  totalDueFlashcards: number
  providersVersion?: number
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSubjectCreated: (subject: SubjectResponse) => void
}

export function HomePage({
  subjects,
  loading,
  totalDueFlashcards,
  providersVersion,
  onOpenSettings,
  onSubjectCreated,
}: HomePageProps) {
  const [creatorOpen, setCreatorOpen] = useState(false)

  return (
    <>
      <HomeHub
        subjects={subjects}
        loading={loading}
        totalDueFlashcards={totalDueFlashcards}
        providersVersion={providersVersion}
        onOpenSettings={onOpenSettings}
        onOpenCreator={() => setCreatorOpen(true)}
      />
      <SubjectCreatorModal
        open={creatorOpen}
        onOpenChange={setCreatorOpen}
        onOpenSettings={onOpenSettings}
        onCreated={(created) => {
          onSubjectCreated(created)
          navigate({ view: 'home' })
        }}
      />
    </>
  )
}
