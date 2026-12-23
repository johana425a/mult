"""Every lesson gets a course of its own, also when lessons share a title (no model is asked)."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
import httpx

from deeptutor.api.routers import courses
from deeptutor.services.courses import CourseService
from integration.deeptutor_bridge import DeepTutorBridge


class LessonCourses(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='lesson-courses-')
        self.addCleanup(folder.cleanup)
        self.service = CourseService(root=Path(folder.name))
        patcher = patch.object(courses, 'get_course_service', return_value=self.service)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = FastAPI()
        self.app.include_router(courses.router, prefix='/api/courses')
        self.asked = []
        self.bridge = DeepTutorBridge()

    async def request(self, method, path, **kwargs):
        self.asked.append((method, path))
        if path == '/api/reading/workspaces':
            return {'workspace_id': f'reading_{len(self.asked)}'}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://fixture') as client:
            response = await client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()

    async def lesson(self, title, goal='Goal'):
        with patch.object(self.bridge, '_request', side_effect=self.request):
            return await self.bridge.create_course(title, ['material'], instructions=goal)

    async def test_lessons_of_one_title_do_not_share_a_course(self):
        made = [await self.lesson('Enzymes', goal) for goal in ('First', 'Second', 'Third')]
        self.assertEqual(len({course['course_id'] for course in made}), 3)
        stored = {course.id: course for course in self.service.list_courses()}
        self.assertEqual([stored[course['course_id']].name for course in made], ['Enzymes', 'Enzymes (2)', 'Enzymes (3)'])
        self.assertEqual([stored[course['course_id']].instructions for course in made], ['First', 'Second', 'Third'])
        for course in made:
            self.assertEqual([item.ref_id for item in stored[course['course_id']].resources], [course['reading_workspace_id']])

    async def test_the_number_fits_into_a_long_name_and_letter_case_does_not_matter(self):
        title = 'Biochemistry of the liver, the kidney, the muscle and the brain, part one'
        for spelling in (title, title.upper()):
            await self.lesson(spelling)
        names = sorted((course.name for course in self.service.list_courses()), key=len)
        self.assertTrue(all(len(name) <= 60 for name in names), names)
        self.assertEqual(sum(name.endswith(' (2)') for name in names), 1)

    async def test_a_first_lesson_asks_once_and_other_failures_are_not_repeated(self):
        await self.lesson('Enzymes')
        self.assertEqual([call for call in self.asked if call[1] == '/api/courses'], [('POST', '/api/courses')])
        self.asked.clear()
        with patch.object(self.service, 'create', side_effect=ValueError('fixture')):
            with self.assertRaises(httpx.HTTPStatusError):
                await self.lesson('Lipids')
        self.assertEqual([call for call in self.asked if call[1] == '/api/courses'], [('POST', '/api/courses')])


if __name__ == '__main__':
    unittest.main()
