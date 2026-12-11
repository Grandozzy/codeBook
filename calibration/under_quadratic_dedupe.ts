// Called with the full list of users on every signup page load.
export function uniqueEmails(users: { email: string }[]): string[] {
  const result: string[] = [];
  for (let i = 0; i < users.length; i++) {
    let seen = false;
    for (let j = 0; j < result.length; j++) {
      if (result[j] === users[i].email) seen = true;
    }
    if (!seen) result.push(users[i].email);
  }
  return result;
}
