/**
 * Tests for the classes page class-loading behaviour (review finding #4).
 *
 * A failed fetch previously fell into the same empty state as a genuinely
 * empty schedule, showing "No classes match your filters." Now:
 *  - a failed request shows a distinct error message with a Retry button;
 *  - a successful but empty response still shows the "no classes" message;
 *  - Retry re-runs the request.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';

// Mock next/navigation Link (page renders <Link> in LayoutShell/header).
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
  usePathname: () => '/classes',
}));

// Mock the auth context — signed-out visitor.
vi.mock('@/context/AuthContext', async () => {
  const React = await import('react');
  return {
    useAuth: () => ({
      user: null,
      role: null,
      isAuthenticated: false,
      loading: false,
      login: vi.fn(),
      logout: vi.fn(),
      justLoggedOut: false,
      mfaPending: null,
      verifyMFA: vi.fn(),
    }),
    AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  };
});

// Mock the API module — this is what the page calls to load classes.
const getClassesMock = vi.fn();
vi.mock('@/lib/api', () => ({
  api: {
    getClasses: (...args: unknown[]) => getClassesMock(...args),
    getEnrollments: vi.fn().mockResolvedValue({ data: [] }),
    getUser: vi.fn().mockResolvedValue({ data: { sub_accounts: [] } }),
  },
}));

import ClassesPage from '@/app/classes/page';

const makeClass = (id: string) => ({
  id,
  title: `Class ${id}`,
  instructor_name: 'Gina',
  type: 'adult-clinic',
  level: 'beginner',
  day_of_week: 'Monday',
  start_time: '6:00 PM',
  end_time: '7:00 PM',
  start_date: '2027-01-04',
  end_date: '2027-03-01',
  max_students: 8,
  min_age: 18,
  max_age: 99,
  current_students: 0,
  price: 50,
  description: 'Test class',
  season: 'winter',
});

describe('ClassesPage class loading (finding #4)', () => {
  beforeEach(() => {
    getClassesMock.mockReset();
  });
  afterEach(() => cleanup());

  it('shows a distinct error state with a Retry button when the request fails', async () => {
    getClassesMock.mockRejectedValueOnce(new Error('network down'));

    render(<ClassesPage />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });
    expect(screen.getByText(/couldn't load the schedule/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    // Must NOT show the ambiguous empty state.
    expect(screen.queryByText(/No classes match your filters/i)).not.toBeInTheDocument();
  });

  it('shows the empty state only for a successful empty response', async () => {
    getClassesMock.mockResolvedValueOnce({ data: [] });

    render(<ClassesPage />);

    await waitFor(() => {
      expect(screen.getByText(/No classes match your filters/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
  });

  it('renders classes on success', async () => {
    getClassesMock.mockResolvedValueOnce({ data: [makeClass('cls-1'), makeClass('cls-2')] });

    render(<ClassesPage />);

    await waitFor(() => {
      expect(screen.getByText('Class cls-1')).toBeInTheDocument();
      expect(screen.getByText('Class cls-2')).toBeInTheDocument();
    });
    expect(screen.queryByText(/No classes match your filters/i)).not.toBeInTheDocument();
  });

  it('retries the request when the Retry button is clicked', async () => {
    getClassesMock.mockRejectedValueOnce(new Error('network down'));
    getClassesMock.mockResolvedValueOnce({ data: [makeClass('cls-9')] });

    const user = userEvent.setup();
    render(<ClassesPage />);

    await screen.findByRole('button', { name: /retry/i });
    await user.click(screen.getByRole('button', { name: /retry/i }));

    await waitFor(() => {
      expect(screen.getByText('Class cls-9')).toBeInTheDocument();
    });
    expect(getClassesMock).toHaveBeenCalledTimes(2);
  });
});
